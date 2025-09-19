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
# State Tracking (JSON file for last synced notes)
# ----------------------------
STATE_FILE = "last_synced.json"

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except json.JSONDecodeError:
            logger.warning("State file corrupted, starting fresh.")
            return {}
    else:
        save_state({})
        return {}

def save_state(state):
    try:
        serializable_state = {k: v if isinstance(v, str) else str(v) for k, v in state.items()}
        with open(STATE_FILE, "w") as f:
            json.dump(serializable_state, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save state file: {e}")

state = load_state()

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
        return tickets[0] if tickets else None
    except Exception as e:
        logger.error(f"Failed to check if job exists in CW: {e}")
        return None

def create_cw_ticket(job):
    headers = get_connectwise_auth_header()
    url = cw_api_url("service/tickets")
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

    created, skipped = 0, 0
    for job in jobs:
        ref = job.get("JobReference")
        if not ref:
            continue
        try:
            if job_exists_in_cw(ref):
                logger.info(f"Job {ref} exists in CW. Skipping.")
                skipped += 1
                continue
            ticket = create_cw_ticket(job)
            logger.info(f"Created CW Ticket {ticket['id']} for Job {ref}.")
            created += 1
        except Exception as e:
            logger.error(f"Error handling job {ref}: {e}")

    logger.info(f"Summary: {len(jobs)} jobs processed → {created} created, {skipped} skipped.")

def sync_jobs_to_arms():
    tickets = get_all_cw_jobs()
    if not tickets:
        logger.info("No tickets found in ConnectWise.")
        return

    for ticket in tickets:
        try:
            job_ref = None
            job_type = None
            for field in ticket.get("customFields", []):
                if field.get("caption") == "ARMs Job Reference" and field.get("value"):
                    job_ref = field.get("value")
                elif field.get("caption") == "ARMS JobType" and field.get("value"):
                    job_type = field.get("value")
            if not job_ref:
                continue

            if job_ref not in state:
                state[job_ref] = current_arms_timestamp()
                save_state(state)

            cw_status = ticket.get("status", {}).get("name", "").lower()
            assignment_status = "Completed" if "close" in cw_status else "Assigned"
            owner = ticket.get("owner", {}).get("name", "").lower()

            update_job_action(
                ActionTakenDateTimeStamp=current_arms_timestamp(),
                job_reference=job_ref,
                job_type=job_type,
                site_code="",
                notes="",
                action_by=owner,
                assignment_status=assignment_status
            )

            notes = get_ticket_notes(ticket["id"])
            if notes:
                for note in notes:
                    note_text = note.get("text", "").strip()
                    note_author = note.get("member", {}).get("identifier", "Unknown")
                    note_date = parser.isoparse(note["_info"]["lastUpdated"])

                    last_synced_str = state.get(job_ref)
                    last_synced_date = parser.isoparse(last_synced_str) if last_synced_str else datetime.min.replace(tzinfo=note_date.tzinfo)

                    if note_text and note_date > last_synced_date:
                        logger.info(f"Updating ARMS for note from {note_author} on {note_date}")
                        update_job_action(
                            ActionTakenDateTimeStamp=note_date.isoformat(timespec='milliseconds'),
                            job_reference=job_ref,
                            job_type=job_type,
                            site_code="",
                            notes=note_text,
                            action_by=note_author,
                            assignment_status=assignment_status
                        )
                        state[job_ref] = note_date.isoformat(timespec='milliseconds')
                        save_state(state)

        except Exception as e:
            logger.error(f"Error processing CW ticket {ticket.get('id')}: {e}")

# ----------------------------
# Main Execution
# ----------------------------
if __name__ == "__main__":
    logger.info("Starting ARMS ==> CW sync....................")
    run_job_sync()         # Sync jobs from ARMS to CW
    logger.info("Starting CW ==> ARMS sync....................")
    sync_jobs_to_arms()     # Sync CW note to ARMS
