import sys
import logging
import azure.functions as func
from sync_arms_cw.main import run_job_sync
from sync_arms_cw.main import sync_jobs_to_arms

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

def main(mytimer: func.TimerRequest) -> None:
    logging.info("Timer function triggered")

    try:
        run_job_sync()
        logging.info("Job sync completed successfully")

        sync_jobs_to_arms()
        logging.info("Closed jobs sync completed successfully")
    except Exception as e:
        logging.error(f"Job sync failed: {e}")
