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
        for name in ["air_quality", "weather", "traffic"]:
            for kind in ["hourly", "versions"]:
                root=source/"incremental"/name/kind
                if root.is_dir():
                    subset=read_store(root, start=start, end=end)
                    if not subset.empty:
                        replace_hours(staging/"incremental"/name/kind, subset, subset.timestamp)
                        if kind=="hourly":
                            watermarks[name]={"max_event_timestamp": subset.timestamp.max().isoformat()}
        atomic_json(staging/"incremental/state.json", {"version":1,"initialized":True,"files":{},"watermarks":watermarks,
                    "pending_hours":[],"pending_dates":[],"integrated_start":frame.timestamp.min().isoformat(),"integrated_through":end.isoformat()})
        ledger=staging/"predictions/forecasts.sqlite"
        ledger.parent.mkdir(parents=True,exist_ok=True)
        reader=sqlite3.connect((source/"predictions/forecasts.sqlite").as_uri()+"?mode=ro",uri=True)
        writer=sqlite3.connect(ledger)
        try:
            reader.backup(writer)
            writer.execute("PRAGMA journal_mode=DELETE")
            rows=writer.execute("SELECT forecast_id FROM forecasts").fetchall()
            if not rows:
                raise ValueError("La demo requiere al menos una predicción real archivada")
        finally:
            writer.close()
            reader.close()
        for forecast_id, in rows:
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
        if len(infos)>200 or sum(info.file_size for info in infos)>256*1024*1024:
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
