
from prefect import serve
from prefect.schedules import Cron

from no2_madrid.orchestration.ingestion_flow import (
    traffic_realtime_flow,
    traffic_historical_flow,
    weather_realtime_flow,
    weather_historical_flow,
    air_quality_realtime_flow,
    air_quality_historical_flow,
    calendar_flow
)


TIMEZONE = "Europe/Madrid"


def start_scheduler():

    # ==========================================
    # REALTIME
    # ==========================================

    traffic_realtime = traffic_realtime_flow.to_deployment(
        name="realtime",
        schedules=[
            Cron(
                "*/5 * * * *",
                timezone=TIMEZONE
            )
        ],
        concurrency_limit=1
    )

    weather_realtime = weather_realtime_flow.to_deployment(
        name="realtime",
        schedules=[
            Cron(
                "16,36,56 * * * *",
                timezone=TIMEZONE
            )
        ],
        concurrency_limit=1
    )

    air_quality_realtime = air_quality_realtime_flow.to_deployment(
        name="realtime",
        schedules=[
            Cron(
                "16,36,56 * * * *",
                timezone=TIMEZONE
            )
        ],
        concurrency_limit=1
    )

    # ==========================================
    # HISTORICAL
    # ==========================================

    traffic_historical = traffic_historical_flow.to_deployment(
        name="historical",
        schedules=[
            Cron(
                "0 2 * * *",
                timezone=TIMEZONE
            )
        ],
        parameters={"start_year": 2023},
        concurrency_limit=1
    )

    weather_historical = weather_historical_flow.to_deployment(
        name="historical",
        schedules=[
            Cron(
                "0 3 * * *",
                timezone=TIMEZONE
            )
        ],
        parameters={"start_year": 2023},
        concurrency_limit=1
    )

    air_quality_historical = air_quality_historical_flow.to_deployment(
        name="historical",
        schedules=[
            Cron(
                "0 4 * * *",
                timezone=TIMEZONE
            )
        ],
        parameters={"start_year": 2023},
        concurrency_limit=1
    )

    # ==========================================
    # CALENDAR
    # ==========================================

    calendar = calendar_flow.to_deployment(
        name="monthly",
        schedules=[
            Cron(
                "0 5 1 * *",
                timezone=TIMEZONE
            )
        ],
        concurrency_limit=1
    )

    # ==========================================
    # START
    # ==========================================

    serve(
        traffic_realtime,
        weather_realtime,
        air_quality_realtime,
        traffic_historical,
        weather_historical,
        air_quality_historical,
        calendar,
        limit=7
    )


if __name__ == "__main__":
    start_scheduler()
