import os
import json
import requests
import base64
import logging
from dotenv import load_dotenv
from datetime import datetime, timezone, timedelta
from dateutil import parser

load_dotenv()

# ----------------------------
# Configure logger
# ----------------------------
logger = logging.getLogger("JobSyncLogger")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)

# ----------------------------
# ARMS Config
# ----------------------------
SERVER_URL = os.getenv("SERVER_URL", "").strip()
ARMS_LOGIN = os.getenv("LOGIN", "").strip()
ARMS_PASSWORD = os.getenv("PASSWORD", "").strip()

GET_JOBS_ENDPOINT = f"{SERVER_URL}/JobService/GetJobs/post"
UPDATE_JOB_ACTION_ENDPOINT = f"{SERVER_URL}/JobService/UpdateJobActionTaken/post"

# ----------------------------
# ConnectWise Config
# ----------------------------
def get_connectwise_auth_header():
    company = os.getenv("COMPANY", "").strip()
    public_key = os.getenv("PUBLICKEY", "").strip()
    private_key = os.getenv("PRIVATEKEY", "").strip()
    client_id = os.getenv("CLIENTID", "").strip()

    credentials = f"{company}+{public_key}:{private_key}"
    encoded_credentials = base64.b64encode(credentials.encode("utf-8")).decode("ascii")

    return {
        "Authorization": f"Basic {encoded_credentials}",
        "clientId": client_id,
        "Accept": "application/vnd.connectwise.com+json",
        "Content-Type": "application/json"
    }

def cw_api_url(path: str) -> str:
    return (
        f"https://api-{os.getenv('CONNECTWISE_API_REGION', 'eu')}.myconnectwise.net/"
        f"{os.getenv('CONNECTWISE_API_RELEASE', 'v4_6_release')}/apis/"
        f"{os.getenv('CONNECTWISE_API_APIVERSION', '3.0')}/{path}"
    )

# ----------------------------
# Utility Functions
# ----------------------------
def current_arms_timestamp():
    tz = timezone(timedelta(hours=1))  # +01:00
    now = datetime.now(tz)
    return now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "+01:00"

# ----------------------------
# ARMS Functions
# ----------------------------
def get_arms_jobs():
    auth = (ARMS_LOGIN, ARMS_PASSWORD)
    headers = {"Content-Type": "application/json"}
    # Will refactor to be able to handle multiple AssignedToContractor values if needed
    body = {
        "GetJobs": {
            "TimeStamp": "2021-10-02T03:44:58.217+01:00",
            "AssignedToContractor": "SN0677",
            "AssignmentStatus": "Assigned"
        }
    }
    try:
        response = requests.post(GET_JOBS_ENDPOINT, headers=headers, auth=auth, json=body, timeout=15)
        response.raise_for_status()
        data = response.json()
        return data.get("GetJobsResponse", {}).get("Jobs", [])
    except Exception as e:
        logger.error(f"Failed to fetch jobs from ARMS: {e}")
        return []

def update_job_action(ActionTakenDateTimeStamp, job_reference, job_type, site_code, notes, action_by, assignment_status="Assigned"):
    auth = (ARMS_LOGIN, ARMS_PASSWORD)
    headers = {"Content-Type": "application/json"}

    payload = {
        "UpdateJobActionTaken": {
            "ActionTakenDateTimeStamp": ActionTakenDateTimeStamp,
            "ActionTakenBy": action_by,
            "JobReference": job_reference,
            "JobType": job_type,
            "SiteCode": site_code,
            "ActionTakenNotes": notes,
            "JobStatus": assignment_status
        }
    }

    try:
        response = requests.post(
            UPDATE_JOB_ACTION_ENDPOINT,
            headers=headers,
            auth=auth,
            json=payload,
            timeout=15
        )
        if response.status_code == 200:
            logger.info(f"Updated ARMS for job {job_reference}.")
        else:
            logger.error(f"ARMS returned HTTP {response.status_code} for job {job_reference}.")
        try:
            return response.json() if response.text.strip() else {}
        except ValueError:
            return {"raw_response": response.text}
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to update job action for {job_reference}: {e}")
        return None

def get_latest_arms_action_time(job_ref, job_type):

    # Fetch the job from ARMS and return the latest ActionTakenDateTime.
    auth = (ARMS_LOGIN, ARMS_PASSWORD)
    headers = {"Content-Type": "application/json"}

    # Will refactor to be able to handle multiple AssignedToContractor values if needed
    body = {"GetJobs": {"TimeStamp": "2021-10-02T03:44:58.217+01:00","AssignedToContractor": "SN0677", "JobRefFilter": job_ref, "JobTypeFilter": job_type}}
    try:
        response = requests.post(GET_JOBS_ENDPOINT, headers=headers, auth=auth, json=body, timeout=15)
        response.raise_for_status()
        data = response.json()
        jobs = data.get("GetJobsResponse", {}).get("Jobs", [])
        if not jobs:
            return None

        notes = jobs[0].get("ActionTakeNotes", [])
        if not notes:
            return None

        return max(
            parser.isoparse(n["ActionTakenDateTime"])
            for n in notes
            if "ActionTakenDateTime" in n
        )
    except Exception as e:
        logger.error(f"Failed to fetch latest ARMS notes for {job_ref}: {e}")
        return None

# ----------------------------
# ConnectWise Functions
# ----------------------------
def get_all_cw_jobs(board_name="Xi Support", location_name="We Are Xi"):
    headers = get_connectwise_auth_header()
    params = {
        "conditions": f'board/name="{board_name}" and location/name="{location_name}"',
        "customFieldConditions": 'caption="ARMS JobType" and value!=" "'
    }
    url = cw_api_url("service/tickets")
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.error(f"Failed to fetch jobs from CW: {e}")
        return []

def get_ticket_notes(ticket_id):
    headers = get_connectwise_auth_header()
    url = cw_api_url(f"service/tickets/{ticket_id}/notes")
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.error(f"Failed to fetch notes for CW ticket {ticket_id}: {e}")
        return []

def job_exists_in_cw(job_reference):
    headers = get_connectwise_auth_header()
    params = {
        "customFieldConditions": f'caption="ARMs Job Reference" and value="{job_reference}"'
    }
    url = cw_api_url("service/tickets")

    try:
        resp = requests.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        tickets = resp.json()
        if tickets:
            return tickets[0]
        return False  
    except requests.exceptions.Timeout:
        logger.error(f"Timeout checking job {job_reference} in CW.")
        return None
    except Exception as e:
        logger.error(f"Failed to check if job exists in CW: {e}")
        return None


def create_cw_ticket(job):
    headers = get_connectwise_auth_header()
    url = cw_api_url("service/tickets")
    # We can always adjust the initial description fields as needed
    initial_description = "\n".join(f"{k}: {job.get(k, '')}" for k in [
        "JobReference","JobType","JobDescription","AssignmentStatus","SiteCode",
        "SiteDescription","AssetNumber","AssetDescription","EquipmentCategory",
        "LocationNo","LocationDescription","FaultService","DateReceived","UpdatedDate",
        "TargetStartDate","TargetCompleteDate","TargetResponseBy","TargetCompleteBy"
    ])
    payload = {
        "summary": f"Job {job['JobReference']} - {job.get('JobDescription','')}",
        "recordType": "ServiceTicket",
        "board": {"id": 29, "name": "Xi Support"},
        "status": {"id": 530, "name": "New"},
        "contactName": "Jackson Kambaragye",
        "contactEmailAddress": "jackson.kambaragye@iufgroup.com",
        "initialDescription": initial_description.strip(),
        "company": {"id": 19620, "identifier": "WAXI", "name": "We Are Xi"},
        "owner": {"id": 236, "identifier": "CRichards", "name": "Charlie Richards"},
        "customFields": [
            {"id": 52, "caption": "ARMs Job Reference", "type": "Text", "entryMethod": "Manual", "value": job["JobReference"]},
            {"id": 54, "caption": "ARMS JobType", "type": "Text", "entryMethod": "Manual", "value": job["JobType"]}
        ]
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=15)
    resp.raise_for_status()
    return resp.json()

# ----------------------------
# Job Sync Functions
# ----------------------------
def run_job_sync():
    jobs = get_arms_jobs()
    if not jobs:
        logger.info("No jobs returned from ARMS. Exiting.")
        return

    created, skipped, deferred = 0, 0, 0

    for job in jobs:
        ref = job.get("JobReference")
        if not ref:
            continue

        try:
            existing_ticket = job_exists_in_cw(ref)

            if existing_ticket is None:

                logger.warning(
                    f"Skipping Job {ref}: Unable to confirm existence in CW (timeout/error)."
                )
                deferred += 1
                continue

            if existing_ticket:
                logger.info(f"Job {ref} already exists in CW (Ticket {existing_ticket['id']}). Skipping.")
                skipped += 1
                continue

            ticket = create_cw_ticket(job)
            logger.info(f"Created CW Ticket {ticket['id']} for Job {ref}.")
            created += 1

        except Exception as e:
            logger.error(f"Error handling job {ref}: {e}")

    logger.info(
        f"Summary: {len(jobs)} jobs processed ==> {created} created, {skipped} skipped, {deferred} deferred."
    )

def sync_jobs_to_arms():
    tickets = get_all_cw_jobs()
    if not tickets:
        logger.info("No tickets found in ConnectWise.")
        return

    for ticket in tickets:
        try:
            job_ref, job_type = None, None
            for field in ticket.get("customFields", []):
                if field.get("caption") == "ARMs Job Reference" and field.get("value"):
                    job_ref = field.get("value")
                elif field.get("caption") == "ARMS JobType" and field.get("value"):
                    job_type = field.get("value")
            if not job_ref:
                continue

            cw_status = ticket.get("status", {}).get("name", "").lower()
            assignment_status = "Completed" if "close" in cw_status else "Assigned"
            owner = ticket.get("owner", {}).get("name", "System Sync")

            # Compare ARMS last note time with CW last updated
            cw_last_updated = parser.isoparse(ticket["_info"]["lastUpdated"])
            arms_last_action = get_latest_arms_action_time(job_ref, job_type)

            if not arms_last_action or cw_last_updated > arms_last_action:
                
                notes = get_ticket_notes(ticket["id"])
                for note in notes:
                    note_text = note.get("text", "").strip()
                    note_author = note.get("member", {}).get("identifier", "Unknown")
                    note_date = parser.isoparse(note["_info"]["lastUpdated"])

                    if note_text and note_date >= cw_last_updated:
                        logger.info(
                            f"[JobRef={job_ref}] Adding CW note  to  ARMS | "
                            f"Author: {note_author} | Date: {note_date} | Text: {note_text[:100]}..."
                        )
                        update_job_action(
                            ActionTakenDateTimeStamp=note_date.isoformat(timespec="milliseconds"),
                            job_reference=job_ref,
                            job_type=job_type,
                            site_code="",
                            notes=note_text,
                            action_by=note_author,
                            assignment_status=assignment_status
                        )
                        logger.info(f"Successfully updated ARMS with new note for Job {job_ref}")
            else:
                logger.info(f"ARMS already has latest notes for {job_ref}, skipping.")

        except Exception as e:
            logger.error(f"Error processing CW ticket {ticket.get('id')}: {e}")

if __name__ == "__main__":
    logger.info("Starting ARMS ==> CW sync....................")
    run_job_sync()
    logger.info("Starting CW ==> ARMS sync....................")
    sync_jobs_to_arms()
