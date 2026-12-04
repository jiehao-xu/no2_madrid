import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.executors.pool import ThreadPoolExecutor

from no2_madrid.ingestion import (
    traffic,
    weather,
    air_quality,
    calendar
)


# Configuración de logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def create_scheduler():

    scheduler = BlockingScheduler(
        timezone="Europe/Madrid",
        executors={
            "default": ThreadPoolExecutor(4),
            "historical": ThreadPoolExecutor(2)
        },
        job_defaults={
            "max_instances": 1,
            "coalesce": True,
            "misfire_grace_time": 120
        }
    )

    # ==========================================
    # INGESTA EN TIEMPO REAL
    # ==========================================

    scheduler.add_job(
        traffic.download_realtime,
        trigger="cron",
        minute="*/5",
        id="traffic_realtime"
    )

    scheduler.add_job(
        weather.download_realtime,
        trigger="cron",
        minute="16,36,56",
        id="weather_realtime"
    )

    scheduler.add_job(
        air_quality.download_realtime,
        trigger="cron",
        minute="16,36,56",
        id="air_quality_realtime"
    )

    # ==========================================
    # INGESTA HISTÓRICA
    # ==========================================

    scheduler.add_job(
        traffic.download_historical,
        trigger="cron",
        hour=2,
        minute=0,
        kwargs={"start_year": 2023},
        id="traffic_historical",
        executor="historical"
    )

    scheduler.add_job(
        weather.download_historical,
        trigger="cron",
        hour=3,
        minute=0,
        kwargs={"start_year": 2023},
        id="weather_historical",
        executor="historical"
    )

    scheduler.add_job(
        air_quality.download_historical,
        trigger="cron",
        hour=4,
        minute=0,
        kwargs={"start_year": 2023},
        id="air_quality_historical",
        executor="historical"
    )

    # ==========================================
    # CALENDARIO LABORAL
    # ==========================================

    scheduler.add_job(
        calendar.download_calendar,
        trigger="cron",
        day=1,
        hour=5,
        minute=0,
        id="calendar"
    )

    return scheduler


def main():

    scheduler = create_scheduler()

    logging.info("Iniciando scheduler de Madrid Air")

    scheduler.print_jobs()

    try:
        scheduler.start()

    except (KeyboardInterrupt, SystemExit):
        logging.info("Deteniendo scheduler")

        if scheduler.running:
            scheduler.shutdown()


if __name__ == "__main__":
    main()