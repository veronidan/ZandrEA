#!/usr/bin/env python3

import argparse
import csv
import json
import os
import sys
import time
from contextlib import nullcontext
from datetime import datetime

METADATA_COLUMNS = {"date", "time", "gtc"}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
COLUMN_MAP_PATH = os.path.join(SCRIPT_DIR, "testdata", "map-afddSubject-to-data-ibal.json")


def load_mapping_file(filename):
    with open(filename) as mapping_file:
        mapping = json.load(mapping_file)
    if not isinstance(mapping, dict):
        raise ValueError("mapping file must contain an object")
    for subject, point_map in mapping.items():
        if not isinstance(point_map, dict):
            raise ValueError(f"mapping for subject {subject!r} must be an object")
        for point, column in point_map.items():
            if not isinstance(point, str) or not isinstance(column, str):
                raise ValueError(
                    f"mapping for subject {subject!r} must map point names to "
                    "CSV column names"
                )
    return mapping



def parse_args():
    cli = argparse.ArgumentParser(
        description="Push data from CSV file to EA backend API via the EA REST server.",
        epilog="""
JSON argument maps each AFDD subject name/point name to a CSV column name, then
validated against the backend /contracts document before upload.
""",
    )
    cli.add_argument(
        "filenames", help="Name of the CSV file(s) to load (- for stdin)", nargs="+"
    )
    cli.add_argument("-l", "--loop", help="Repeat forever", action="store_true")
    cli.add_argument(
        "-i", "--interval", help="Time to pause between samples", type=int, default=0
    )
    cli.add_argument(
        "-t",
        "--time",
        help="Starting timestamp override; use 'now' for current time",
    )
    cli.add_argument(
        "-s",
        "--timestep",
        help="Seconds to increment timestamp between samples when --time is used",
        type=int,
        default=60,
    )
    cli.add_argument("-u", "--baseurl", help="Base URL to use for REST API")
    cli.add_argument(
        "-p",
        "--port",
        help="Port number to use for REST API URL (EA_PORT)",
        type=int,
        default=int(os.getenv("EA_PORT", "9876")),
    )
    cli.add_argument(
        "-H",
        "--host",
        help="Hostname to use for REST API URL (EA_HOST)",
        default=os.getenv("EA_HOST", "127.0.0.1"),
    )
    cli.add_argument(
        "-P",
        "--protocol",
        help="Protocol to use for REST API URL (EA_PROTO)",
        default=os.getenv("EA_PROTO", "http"),
    )
    cli.add_argument(
        "-A",
        "--api-path",
        help="Path prefix to use for REST API URL (EA_APIPATH)",
        default=os.getenv("EA_APIPATH", ""),
    )
    cli.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate through /contracts and print payloads without uploading samples",
    )
    cli.add_argument(
        "--max-rows",
        type=int,
        help="Stop after this many CSV data rows per file",
    )
    cli.add_argument(
        "--timeout",
        type=float,
        default=float(os.getenv("EA_TIMEOUT", "30")),
        help="HTTP request timeout in seconds (EA_TIMEOUT; default: 30)",
    )
    return cli.parse_args()


def base_url(args):
    if args.baseurl:
        return args.baseurl.rstrip("/")
    apipath = args.api_path.strip().rstrip("/")
    default = f"{args.protocol}://{args.host}:{args.port}{apipath}"
    return os.getenv("EA_BASEURL", default).rstrip("/")


class RestClient:
    def __init__(self, baseurl, max_seen_alerts=1000, timeout=30.0):
        import requests

        if max_seen_alerts < 1:
            raise ValueError("max_seen_alerts must be at least 1")
        if timeout is not None and timeout <= 0:
            raise ValueError("timeout must be greater than 0")

        self.baseurl = baseurl
        self.headers = {"Content-Type": "application/json"}
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(self.headers)

        self.seen_alerts = {}
        self.max_seen_alerts = max_seen_alerts
        self.last_seq = None
        self.last_alert_id = None
        self.last_alertseq = None
        self._step_alertseq = None

    def close(self):
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    @staticmethod
    def _is_int(value):
        return isinstance(value, int) and not isinstance(value, bool)

    def _reset_alert_cursor(self):
        self.seen_alerts.clear()
        self.last_alert_id = None
        self.last_alertseq = None
        self._step_alertseq = None

    def _observe_server_counters(self, payload):
        if not isinstance(payload, dict):
            return False
        server_seq = payload.get("seq")
        server_alertseq = payload.get("alertseq")
        restarted = (
            (
                self._is_int(server_seq)
                and self.last_seq is not None
                and server_seq < self.last_seq
            )
            or (
                self._is_int(server_alertseq)
                and self.last_alertseq is not None
                and server_alertseq < self.last_alertseq
            )
        )
        if restarted:
            self._reset_alert_cursor()
        if self._is_int(server_seq):
            self.last_seq = server_seq
        return restarted

    def request(self, method, path, **kwargs):
        kwargs.setdefault("timeout", self.timeout)
        response = self.session.request(method, f"{self.baseurl}{path}", **kwargs)
        if not 200 <= response.status_code <= 299:
            raise RuntimeError(
                f"{method} {path} failed with HTTP {response.status_code}: {response.text}"
            )
        return response

    def get_contracts(self):
        payload = self.request("GET", "/contracts").json()
        self._observe_server_counters(payload)
        return payload

    def sample_time_step(self, timestamp, values_by_subject):
        body = {"time": timestamp, "values_by_subject": values_by_subject}
        payload = self.request("PUT", "/ctrl/sampletimestep-named", json=body).json()
        self._observe_server_counters(payload)
        alertseq = payload.get("alertseq") if isinstance(payload, dict) else None
        self._step_alertseq = alertseq if self._is_int(alertseq) else None
        return payload

    def _alert_key(self, alert):
        if isinstance(alert, dict):
            if "id" in alert:
                return alert["id"]
            return json.dumps(alert, sort_keys=True)
        return str(alert)

    def new_alerts_then_clear(self, force=False):
        step_alertseq = self._step_alertseq
        self._step_alertseq = None

        if (
            not force
            and self.last_alertseq is not None
            and step_alertseq is not None
            and step_alertseq == self.last_alertseq
        ):
            return []

        params = (
            {"after_id": self.last_alert_id}
            if self.last_alert_id is not None
            else None
        )
        payload = self.request("GET", "/alerts", params=params).json()
        restarted = self._observe_server_counters(payload)
        if restarted and params is not None:
            payload = self.request("GET", "/alerts").json()
            self._observe_server_counters(payload)

        prev_alertseq = self.last_alertseq
        server_alertseq = payload.get("alertseq") if isinstance(payload, dict) else None
        if self._is_int(server_alertseq):
            self.last_alertseq = server_alertseq

        alerts = payload.get("alerts", []) if isinstance(payload, dict) else []
        if not alerts:
            return []

        expected_next_id = (
            self.last_alert_id + 1
            if self.last_alert_id is not None
            else None
        )
        if expected_next_id is not None:
            first_alert = alerts[0]
            first_id = first_alert.get("id") if isinstance(first_alert, dict) else None
            if self._is_int(first_id) and first_id > expected_next_id:
                dropped = first_id - expected_next_id
                print(
                    f"WARNING: {dropped} alert(s) were evicted from the server buffer "
                    f"before polling (ids {expected_next_id}..{first_id - 1})",
                    file=sys.stderr,
                )

        new_alerts = []
        effective_cap = max(self.max_seen_alerts, len(alerts))

        for alert in alerts:
            alert_id = alert.get("id") if isinstance(alert, dict) else None
            if self._is_int(alert_id) and (
                self.last_alert_id is None or alert_id > self.last_alert_id
            ):
                self.last_alert_id = alert_id

            key = self._alert_key(alert)

            if key in self.seen_alerts:
                self.seen_alerts[key] = self.seen_alerts.pop(key)
            else:
                while len(self.seen_alerts) >= effective_cap:
                    oldest_key = next(iter(self.seen_alerts))
                    del self.seen_alerts[oldest_key]

                self.seen_alerts[key] = alert
                new_alerts.append(alert)

        return new_alerts

    def case_keys(self, subject):
        return (
            self.request("GET", "/casekeys", json={"subject": subject})
            .json()
            .get("casekeys", [])
        )

    def case(self, case_key, subject):
        return self.request(
            "GET", "/case", json={"key": case_key, "subject": subject}
        ).json()


def discover_subjects_from_contracts(contract_doc):
    subjects = {}
    contracts_by_id = {
        contract.get("id"): contract for contract in contract_doc.get("contracts", [])
    }
    for subject in contract_doc.get("subjects", []):
        contract_id = subject.get("contract")
        contract = contracts_by_id.get(contract_id)
        if contract is None:
            print(
                f"WARNING: subject {subject.get('key')} ({subject.get('name')}) "
                f"uses unsupported contract {contract_id}"
            )
            continue
        name = subject.get("name")
        if name:
            subjects[name] = {"subject": subject, "contract": contract}
        print(
            f"Subject {subject.get('key')} ({subject.get('name')}) uses contract {contract_id}"
        )
    if not subjects:
        raise RuntimeError("/contracts did not provide any subjects")
    return subjects


def build_column_map(fieldnames, subjects_by_name, mapping):
    if not fieldnames:
        raise ValueError("CSV file has no header")
    fieldnames = set(fieldnames)

    column_map = {}
    for subject_name, point_map in mapping.items():
        subject_contract = subjects_by_name.get(subject_name)
        if subject_contract is None:
            raise ValueError(
                f"mapping references subject {subject_name!r}, "
                "but /contracts does not list that subject"
            )

        subject = subject_contract["subject"]
        contract = subject_contract["contract"]
        expected_points = set(contract.get("points", []))
        mapped_points = set(point_map)

        unknown_points = sorted(mapped_points - expected_points)
        if unknown_points:
            raise ValueError(
                f"mapping for subject {subject_name!r} references points not listed "
                f"in /contracts: {', '.join(unknown_points)}"
            )

        missing_points = sorted(expected_points - mapped_points)
        if missing_points:
            raise ValueError(
                f"mapping for subject {subject_name!r} is missing required points "
                f"from /contracts: {', '.join(missing_points)}"
            )

        for point, column in point_map.items():
            if column not in fieldnames:
                raise ValueError(
                    f"mapping for subject {subject_name!r} point {point!r} uses "
                    f"CSV column {column!r}, but that column is not in the file"
                )
            if column in column_map:
                previous = column_map[column]
                raise ValueError(
                    f"CSV column {column!r} is mapped more than once "
                    f"({previous['subject']['name']}:{previous['point']} and "
                    f"{subject_name}:{point})"
                )
            column_map[column] = {"subject": subject, "point": point}

    if not column_map:
        raise ValueError("CSV mapping did not produce any sample columns")

    return column_map


def row_timestamp(row, override_timestamp):
    if override_timestamp is not None:
        return override_timestamp
    return parse_timestamp(f"{row['date']} {row['time']}")


def parse_timestamp(value):
    value = value.strip()
    for fmt in (
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return int(time.mktime(datetime.strptime(value, fmt).timetuple()))
        except ValueError:
            pass
    try:
        from dateutil.parser import parse
    except ImportError as err:
        raise ValueError(
            f"could not parse timestamp {value!r}; install python-dateutil for "
            "non-standard timestamp formats"
        ) from err
    return int(time.mktime(parse(value).timetuple()))


def row_values_by_subject(row, column_map):
    values_by_subject_key = {}
    for column, mapping in column_map.items():
        raw = row.get(column)
        if raw is None or raw.strip() == "":
            raise ValueError(f"missing value in column {column}")
        subject = mapping["subject"]
        subject_key = subject["key"]
        values_by_subject_key.setdefault(
            subject_key, {"subject": subject, "values": {}}
        )
        values_by_subject_key[subject_key]["values"][mapping["point"]] = float(raw)

    values_by_subject = []
    for subject_key in sorted(values_by_subject_key):
        subject_values = values_by_subject_key[subject_key]
        values_by_subject.append(
            {"subject": subject_key, "values": subject_values["values"]}
        )
    return values_by_subject


def open_csv(filename):
    if filename == "-":
        return nullcontext(sys.stdin)
    if not os.access(filename, os.R_OK):
        raise FileNotFoundError(f"datafile {filename!r} is not readable")
    return open(filename, newline="")


def read_csv_rows(filename):
    with open_csv(filename) as csvfile:
        reader = csv.DictReader(csvfile)
        return reader.fieldnames, list(reader)


def run_rows(filename, rows, column_map, args, client, override_timestamp):
    rows_processed = 0
    for linenum, row in enumerate(rows, start=2):
        if args.max_rows is not None and rows_processed >= args.max_rows:
            break

        ts = row_timestamp(row, override_timestamp)
        try:
            values_by_subject = row_values_by_subject(row, column_map)
        except ValueError as err:
            raise ValueError(f"{filename}:{linenum}: {err}") from err

        if args.dry_run:
            print(json.dumps({"time": ts, "values_by_subject": values_by_subject}))
        else:
            client.sample_time_step(ts, values_by_subject)

        if not args.dry_run:
            for alert in client.new_alerts_then_clear(force=(args.interval > 0)):
                print(alert.get("message", alert) if isinstance(alert, dict) else alert)

        rows_processed += 1
        print(f"Single step {rows_processed} taken for timestamp {ts}")

        if override_timestamp is not None:
            override_timestamp += args.timestep

        if args.interval > 0:
            time.sleep(args.interval)

    return override_timestamp


def report_cases(client, subjectkeys):
    for subject in subjectkeys:
        for case_key in client.case_keys(subject):
            print("")
            case = client.case(case_key, subject)
            if case.get("error") is None:
                print(
                    "WARNING: case {} from subject {}: {}: {}".format(
                        case_key, subject, case.get("label"), case.get("report")
                    )
                )
            else:
                print(f"ERROR: case {case_key} from subject {subject}: SayCase failed")


def main():
    args = parse_args()
    with RestClient(base_url(args), timeout=args.timeout) as client:
        contract_doc = client.get_contracts()
        subjectkeys = [
            subject["key"]
            for subject in contract_doc.get("subjects", [])
            if "key" in subject
        ]
        subjects_by_name = discover_subjects_from_contracts(contract_doc)

        column_mapping = load_mapping_file(COLUMN_MAP_PATH)

        override_timestamp = None
        if args.time == "now":
            override_timestamp = int(time.time())
        elif args.time is not None:
            override_timestamp = parse_timestamp(args.time)

        while True:
            for filename in args.filenames:
                fieldnames, rows = read_csv_rows(filename)
                column_map = build_column_map(fieldnames, subjects_by_name, column_mapping)

                override_timestamp = run_rows(
                    filename,
                    rows,
                    column_map,
                    args,
                    client,
                    override_timestamp,
                )

            if not args.loop:
                break

        if not args.dry_run:
            for alert in client.new_alerts_then_clear(force=True):
                print(alert.get("message", alert) if isinstance(alert, dict) else alert)
            report_cases(client, subjectkeys)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\\nStopped by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as err:
        print(f"ERROR: {err}", file=sys.stderr)
        sys.exit(1)
