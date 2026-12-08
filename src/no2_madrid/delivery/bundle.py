"""Exportar/importar una instantánea real sin claves ni histórico de entrenamiento."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

import pandas as pd

from no2_madrid.processing.incremental import locked, read_store, replace_hours, atomic_json
from no2_madrid.processing.utils import PROCESSED_DIR


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def portable_file_state(source, staging):
    """Índices de los snapshots estables de Actions; nunca rutas absolutas del runner."""
    path = source/"incremental/state.json"
    if not path.is_file():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    result = {}
    raw = (source.parent/"raw").resolve()
    for filename, entry in state.get("files", {}).items():
        candidate = Path(filename).resolve()
        if not candidate.is_relative_to(raw) or candidate.name not in {"current.csv", "current.xml", "calendar.csv"}:
            continue
        record = dict(entry)
        if record.get("index"):
            index = Path(record["index"]).resolve()
            if not index.is_relative_to((source/"incremental/indexes").resolve()) or not index.is_file():
                continue
            relative = index.relative_to(source.resolve())
            destination = staging/relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(index, destination)
            record["index"] = "@processed/" + relative.as_posix()
        result["@raw/" + candidate.relative_to(raw).as_posix()] = record
    return result


def restore_file_state(staging, target, members):
    path = staging/"incremental/state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    restored = {}
    for filename, entry in state.get("files", {}).items():
        if not filename.startswith("@raw/"):
            raise ValueError("Estado incremental sin rutas portátiles")
        relative = PurePosixPath(filename.removeprefix("@raw/"))
        if relative.is_absolute() or ".." in relative.parts or "\\" in filename or ":" in filename:
            raise ValueError("Ruta no permitida en el estado incremental")
        record = dict(entry)
        if record.get("index"):
            relative_index = record["index"].removeprefix("@processed/")
            if not record["index"].startswith("@processed/incremental/indexes/") or relative_index not in members:
                raise ValueError("Índice no incluido en el paquete")
            record["index"] = str(target.joinpath(*PurePosixPath(relative_index).parts))
        # La fecha de descarga cambia en el nuevo runner: se compara el SHA256.
        record.pop("mtime_ns", None)
        restored[str(target.parent.joinpath("raw", *relative.parts).resolve())] = record
    state["files"] = restored
    atomic_json(path, state)


def export_bundle(processed_dir, output, days=28):
    source, output = Path(processed_dir).resolve(), Path(output).resolve()
    if not 8 <= days <= 31:
        raise ValueError("La demo requiere entre 8 y 31 días de contexto")
    for relative in ["models/final_24h.joblib", "calendar/calendar.parquet", "predictions/forecasts.sqlite"]:
        if not (source/relative).is_file():
            raise FileNotFoundError(f"Falta un artefacto de la pipeline real: {relative}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with locked(source), TemporaryDirectory(prefix="no2-export-") as temporary:
        staging = Path(temporary)
        files = sorted((source/"integrated/operational").glob("*.parquet"))
        if not files:
            raise FileNotFoundError("Falta la integración operativa real")
        end = pd.to_datetime(pd.read_parquet(files[-1], columns=["timestamp"]).timestamp, utc=True).max()
        start = end-pd.Timedelta(days=days)+pd.Timedelta(hours=1)
        frame = read_store(source/"integrated/operational", start=start, end=end)
        replace_hours(staging/"integrated/operational", frame, frame.timestamp)
        for relative in ["models/final_24h.joblib", "calendar/calendar.parquet", "air_quality/stations.parquet"]:
            if (source/relative).is_file():
                target=staging/relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source/relative, target)
        # Conservar prioridad y agregaciones para continuar incrementalmente en otro equipo.
        watermarks = {}
        state_path = source/"incremental/state.json"
        original_state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
        if "calendar" in original_state.get("watermarks", {}):
            watermarks["calendar"] = original_state["watermarks"]["calendar"]
        for name in ["air_quality", "weather", "traffic"]:
            kinds = ["hourly", "versions", "records"] + (["intervals", "events"] if name == "traffic" else [])
            for kind in kinds:
                root=source/"incremental"/name/kind
                if root.is_dir():
                    lower = max(start, end-pd.Timedelta(hours=2)) if kind in {"intervals", "events"} else start
                    subset=read_store(root, start=lower, end=end)
                    if not subset.empty:
                        replace_hours(staging/"incremental"/name/kind, subset, subset.timestamp)
                        if kind=="hourly":
                            watermarks[name]={**original_state.get("watermarks", {}).get(name, {}),
                                              "max_event_timestamp": subset.timestamp.max().isoformat()}
        file_state = portable_file_state(source, staging)
        atomic_json(staging/"incremental/state.json", {"version":1,"initialized":True,"files":file_state,"watermarks":watermarks,
                    "pending_hours":[],"pending_dates":[],"integrated_start":frame.timestamp.min().isoformat(),"integrated_through":end.isoformat()})
        ledger=staging/"predictions/forecasts.sqlite"
        ledger.parent.mkdir(parents=True,exist_ok=True)
        reader=sqlite3.connect((source/"predictions/forecasts.sqlite").as_uri()+"?mode=ro",uri=True)
        writer=sqlite3.connect(ledger)
        try:
            reader.backup(writer)
            writer.execute("PRAGMA journal_mode=DELETE")
            rows=writer.execute("SELECT forecast_id FROM forecasts").fetchall()
            recent_ids = {row[0] for row in writer.execute(
                "SELECT forecast_id FROM forecasts WHERE origin_timestamp >= ?", (start.isoformat(),))}
            if not rows:
                raise ValueError("La demo requiere al menos una predicción real archivada")
        finally:
            writer.close()
            reader.close()
        # El ledger completo conserva la identidad de todos los pronósticos.
        # Las explicaciones detalladas del paquete se limitan a su ventana de datos.
        for forecast_id, in rows:
            if forecast_id not in recent_ids:
                continue
            relative=Path("predictions/explanations")/f"{forecast_id}.json"
            if (source/relative).is_file():
                (staging/relative).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source/relative,staging/relative)
        for relative in ["predictions/latest_cycle.json","predictions/latest_forecast.json"]:
            if (source/relative).is_file():
                data=json.loads((source/relative).read_text(encoding="utf-8"))
                if isinstance(data.get("processing"),dict):
                    data["processing"]["path"]="integrated/operational"
                # Sólo resultados públicos; un error puede contener una ruta del equipo original.
                data.pop("reason",None)
                atomic_json(staging/relative,data)
        manifest={"version":1,"kind":"real_operational_snapshot","created_at":datetime.now(timezone.utc).isoformat(),
                  "start_timestamp":frame.timestamp.min().isoformat(),"end_timestamp":end.isoformat(),
                  "rows":len(frame),"columns":len(frame.columns),"forecast_count":len(rows),
                  "model_sha256":sha256(staging/"models/final_24h.joblib"),
                  "purpose":"Demo de consulta e inferencia. Subconjunto real, no dataset para entrenar o reevaluar test.",
                  "files":{path.relative_to(staging).as_posix():sha256(path) for path in sorted(staging.rglob("*")) if path.is_file()}}
        atomic_json(staging/"manifest.json",manifest)
        temporary_zip=output.with_suffix(output.suffix+".part")
        with ZipFile(temporary_zip,"w",compression=ZIP_DEFLATED) as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path,path.relative_to(staging).as_posix())
        temporary_zip.replace(output)
    checksum=sha256(output)
    output.with_suffix(output.suffix+".sha256").write_text(f"{checksum}  {output.name}\n",encoding="ascii")
    return {"archive":str(output),"sha256":checksum,"bytes":output.stat().st_size,"manifest":manifest}


def import_bundle(archive_path, processed_dir):
    """No sobrescribe datos; valida contenido y rutas antes de extraer archivos."""
    target=Path(processed_dir).resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError("El directorio de destino debe estar vacío; no se sobrescriben datos existentes")
    target.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(archive_path) as archive:
        infos=archive.infolist()
        if len(infos)>4096 or sum(info.file_size for info in infos)>256*1024*1024:
            raise ValueError("Paquete de demo demasiado grande")
        names=[info.filename for info in infos]
        if len(names)!=len(set(names)):
            raise ValueError("El paquete contiene nombres duplicados")
        for info in infos:
            path=PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename or ":" in info.filename or stat.S_ISLNK(info.external_attr>>16):
                raise ValueError("Ruta no permitida dentro del paquete")
        manifest=json.loads(archive.read("manifest.json"))
        if manifest.get("version")!=1 or manifest.get("kind")!="real_operational_snapshot":
            raise ValueError("Formato de paquete no soportado")
        if set(names)!={"manifest.json",*manifest["files"]}:
            raise ValueError("El contenido no coincide con el manifiesto")
        for name,expected in manifest["files"].items():
            if hashlib.sha256(archive.read(name)).hexdigest()!=expected:
                raise ValueError(f"Checksum incorrecto: {name}")
        if manifest["files"].get("models/final_24h.joblib")!=manifest.get("model_sha256"):
            raise ValueError("El modelo no coincide con el manifiesto")
        # El staging está bajo el mismo padre, evitando un traslado entre volúmenes.
        with TemporaryDirectory(prefix="no2-import-",dir=target.parent) as temporary:
            staging=Path(temporary)/"processed"
            staging.mkdir()
            for info in infos:
                destination=staging.joinpath(*PurePosixPath(info.filename).parts)
                destination.parent.mkdir(parents=True,exist_ok=True)
                destination.write_bytes(archive.read(info))
            restore_file_state(staging, target, manifest["files"])
            if staging.parent.resolve()!=target.parent/Path(temporary).name:
                raise ValueError("Staging fuera del directorio esperado")
            if target.exists():
                target.rmdir()  # Sólo se admite un destino vacío.
            staging.replace(target)
    return {"processed_dir":str(target),"manifest":manifest}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    export=commands.add_parser("export")
    export.add_argument("--processed-dir",type=Path,default=PROCESSED_DIR)
    export.add_argument("--output",type=Path,required=True)
    export.add_argument("--days",type=int,default=28)
    load=commands.add_parser("import")
    load.add_argument("--input",type=Path,required=True)
    load.add_argument("--processed-dir",type=Path,default=PROCESSED_DIR)
    args=parser.parse_args()
    result=export_bundle(args.processed_dir,args.output,args.days) if args.command=="export" else import_bundle(args.input,args.processed_dir)
    print(json.dumps({key:value for key,value in result.items() if key!="manifest"},indent=2))


if __name__=="__main__":
    main()
