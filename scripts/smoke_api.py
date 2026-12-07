"""Evidencia HTTP de que el dashboard usa los mismos resultados del backend."""

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import urllib.parse


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",default="http://127.0.0.1:8000")
    parser.add_argument("--api-key-env",default="NO2_API_API_KEY")
    parser.add_argument("--expect-data",action="store_true")
    parser.add_argument("--allow-archived-snapshot",action="store_true",help="Verificar fechas archivadas sin exigir observaciones de las últimas 48 h")
    parser.add_argument("--wait-seconds",type=int,default=45)
    parser.add_argument("--output",type=Path,default=Path("reports/ci/http.json"))
    args=parser.parse_args()
    key=os.environ.get(args.api_key_env)
    headers={"X-API-Key":key} if key else {}
    checks=[]

    def get(path):
        request=urllib.request.Request(args.base_url.rstrip("/")+path,headers=headers)
        try:
            with urllib.request.urlopen(request,timeout=10) as response:
                return response.status,response.read(),response.headers
        except urllib.error.HTTPError as error:
            return error.code,error.read(),error.headers

    started=time.monotonic()
    while True:
        try:
            if get("/health")[0]==200:
                break
        except (OSError,ValueError):
            pass
        if time.monotonic()-started>args.wait_seconds:
            raise RuntimeError("La API no respondió al healthcheck dentro del plazo")
        time.sleep(.5)
    for path in ["/health","/dashboard","/assets/dashboard.js","/dashboard/data","/health/ready"]:
        status,body,response_headers=get(path)
        allowed=(200,503) if path=="/health/ready" else (200,)
        if status not in allowed:
            raise RuntimeError(f"Respuesta inesperada para {path}: {status}")
        if not response_headers.get("X-Request-ID"):
            raise RuntimeError("Falta el identificador de petición")
        checks.append({"path":path,"status":status,"request_id":response_headers.get("X-Request-ID")})
        if path=="/dashboard":
            if b"forecast-value" not in body or b"/assets/dashboard.js" not in body:
                raise RuntimeError("La respuesta no contiene el dashboard esperado")
        if path=="/assets/dashboard.js" and b"/dashboard/data" not in body:
            raise RuntimeError("El frontend no consulta el endpoint de datos")
        if path=="/dashboard/data":
            dashboard=json.loads(body)
    status,body,_=get("/forecast")
    agreement=False
    if args.expect_data:
        if status!=200:
            raise RuntimeError(f"Falta la predicción real archivada: {status}")
        forecast=json.loads(body)
        agreement=(forecast["forecast_id"]==dashboard["forecast"]["forecast_id"] and
                   math.isclose(forecast["prediction"],dashboard["forecast"]["prediction"],abs_tol=1e-7))
        if not agreement:
            raise RuntimeError("El panel y la API no muestran la misma predicción")
        if not dashboard["recent_observations"]:
            if not args.allow_archived_snapshot or dashboard.get("deployment_mode") != "snapshot":
                raise RuntimeError("Faltan observaciones reales recientes en el panel")
            from datetime import timedelta
            observed=datetime.fromisoformat(forecast["latest_observation_timestamp"])
            query=urllib.parse.urlencode({"start":(observed-timedelta(hours=24)).isoformat(),"end":observed.isoformat()})
            archived_status,archived_body,_=get("/observations?"+query)
            if archived_status!=200 or not json.loads(archived_body).get("items"):
                raise RuntimeError("Faltan observaciones archivadas para verificar la instantánea")
    elif status not in (200,404,503):
        raise RuntimeError(f"Respuesta incorrecta al consultar predicción: {status}")
    checks.append({"path":"/forecast","status":status})
    report={"checked_at":datetime.now(timezone.utc).isoformat(),"base_url":args.base_url,"passed":True,
            "expected_data":args.expect_data,"archived_snapshot_allowed":args.allow_archived_snapshot,
            "dashboard_matches_backend":agreement,"checks":checks,
            "gemini_called":False,"note":"Prueba HTTP real; no sustituye la comprobación visual en navegador"}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__=="__main__":
    sys.exit(main())
