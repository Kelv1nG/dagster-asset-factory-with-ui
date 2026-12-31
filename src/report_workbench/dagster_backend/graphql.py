"""Bounded loopback GraphQL transport; never accepts browser-supplied queries."""

import json
from dataclasses import asdict
from urllib.request import ProxyHandler, Request, build_opener

from pydantic import TypeAdapter, ValidationError

from report_workbench.dagster_backend.models import (
    AssetKeyPath,
    EngineOperationError,
    EngineUnavailable,
    EventPage,
    LogPage,
    NativeRun,
    PreparedReport,
)
from report_workbench.domain.issues import WorkbenchIssue
from report_workbench.execution.partitions import native_partition_tags

REPOSITORIES = """{
  repositoriesOrError {
    __typename
    ... on RepositoryConnection { nodes { name location { name } } }
    ... on PythonError { message }
  }
}"""

RUN_FIELDS = """runId status startTime endTime creationTime tags { key value }
assetSelection { path }"""
LAUNCH = """mutation($params:ExecutionParams!){launchRun(executionParams:$params){
__typename ...on LaunchRunSuccess{run{runId}}
...on RunConfigValidationInvalid{errors{message}}
...on PythonError{message} ...on PipelineNotFoundError{message}
...on InvalidSubsetError{message}
}}"""
EVENTS = """query($id:ID!,$cursor:String,$limit:Int){
logsForRun(runId:$id,afterCursor:$cursor,limit:$limit){__typename
...on EventConnection{cursor hasMore events{__typename
...on MessageEvent{message timestamp level stepKey eventType}
...on ExecutionStepFailureEvent{failureMetadata{metadataEntries{label ...on TextMetadataEntry{text}}}}
...on LogsCapturedEvent{fileKey}
...on AssetCheckEvaluationEvent{evaluation{assetKey{path} checkName success metadataEntries{label ...on IntMetadataEntry{intValue}}}}
...on MaterializationEvent{assetKey{path} partition metadataEntries{label ...on TextMetadataEntry{text} ...on IntMetadataEntry{intValue}}}
}} ...on PythonError{message}
}}"""


_ISSUE = TypeAdapter(WorkbenchIssue)


def _failure_issue(event: dict) -> dict | None:
    """A missing or incompatible optional payload must never break polling."""
    metadata = event.get("failureMetadata") or {}
    if not isinstance(metadata, dict) or not isinstance(
        metadata.get("metadataEntries"), list
    ):
        return None
    for field in metadata["metadataEntries"]:
        if not isinstance(field, dict) or field.get("label") != "workbench_issue":
            continue
        text = field.get("text")
        if not isinstance(text, str) or len(text) > 16000:
            continue
        try:
            issue = _ISSUE.validate_json(text, strict=True)
        except ValidationError:
            continue
        if issue.code.strip() and issue.title.strip() and issue.message.strip():
            return asdict(issue)
    return None


class DagsterApi:
    def __init__(
        self,
        port: int,
        *,
        workspace_id: str = "",
        path_prefix: str = "",
        generation_id: str = "",
    ):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid local engine port")
        if path_prefix and (
            not path_prefix.startswith("/") or path_prefix.endswith("/")
        ):
            raise ValueError("Invalid private engine path")
        self.url = f"http://127.0.0.1:{port}{path_prefix}/graphql"
        self.opener = build_opener(ProxyHandler({}))
        self.workspace_id = workspace_id
        self.generation_id = generation_id
        self.repository: str | None = None

    def execute(
        self, query: str, variables: dict | None = None, *, timeout: float = 10
    ) -> dict:
        request = Request(
            self.url,
            data=json.dumps({"query": query, "variables": variables or {}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ValueError("Engine response is too large")
            result = json.loads(body)
            if (
                not isinstance(result, dict)
                or result.get("errors")
                or not isinstance(result.get("data"), dict)
            ):
                raise ValueError(
                    "Invalid engine response: "
                    + str(result.get("errors") if isinstance(result, dict) else result)
                )
            return result["data"]
        except (OSError, ValueError) as error:
            raise EngineUnavailable(
                f"The report engine is unavailable: {error}"
            ) from error

    def ready(self) -> bool:
        data = self.execute(REPOSITORIES, timeout=1)["repositoriesOrError"]
        if data.get("__typename") == "RepositoryConnection":
            for node in data["nodes"]:
                if node["location"]["name"] == "workbench":
                    self.repository = node["name"]
                    return True
        return False

    def selector(self) -> dict:
        if not self.repository:
            raise EngineUnavailable("The report code location has not loaded")
        return {
            "repositoryLocationName": "workbench",
            "repositoryName": self.repository,
            "pipelineName": "workbench_report",
        }

    def job_tags(self) -> dict[str, str]:
        result = self.execute(
            "query($selector:PipelineSelector!){pipelineOrError(params:$selector){__typename ...on Pipeline{tags{key value}} ...on PythonError{message}}}",
            {"selector": self.selector()},
        )["pipelineOrError"]
        if result["__typename"] != "Pipeline":
            raise EngineUnavailable(
                "The report job could not be loaded: "
                + str(result.get("message", result["__typename"]))
            )
        return {tag["key"]: tag["value"] for tag in result["tags"]}

    def reload_location(self, expected_snapshot_id: str) -> None:
        result = self.execute(
            'mutation{reloadRepositoryLocation(repositoryLocationName:"workbench"){__typename ...on PythonError{message}}}',
            timeout=30,
        )["reloadRepositoryLocation"]
        if result["__typename"] != "WorkspaceLocationEntry":
            raise EngineUnavailable(
                "The report code could not be reloaded: "
                + str(result.get("message", result["__typename"]))
            )
        if self.job_tags().get("workbench/snapshot_id") != expected_snapshot_id:
            raise EngineUnavailable(
                "The loaded report snapshot does not match the saved revision"
            )

    def launch(
        self,
        prepared: PreparedReport,
        launch_id: str,
        month: str,
        asset_keys: tuple[AssetKeyPath, ...],
        *,
        variant: str | None = None,
        parent_launch: str | None = None,
        checks: dict | None = None,
    ) -> str:
        tags = {
            **({"workbench/parent_launch": parent_launch} if parent_launch else {}),
            **native_partition_tags(month, variant),
            "analyst_launch": launch_id,
            "workbench/workspace_id": self.workspace_id,
            "workbench/service_generation": self.generation_id,
            "workbench/report_id": prepared.report_id,
            "workbench/location": prepared.location,
            "workbench/snapshot_id": prepared.snapshot_id,
        }
        params = {
            "selector": {
                **self.selector(),
                "assetSelection": [{"path": list(key)} for key in asset_keys],
            },
            "runConfigData": {},
            "executionMetadata": {
                "tags": [{"key": key, "value": value} for key, value in tags.items()]
            },
        }
        if checks:
            # An explicit empty list prevents Dagster from auto-selecting skipped checks.
            params["selector"]["assetCheckSelection"] = [
                {
                    "assetKey": {"path": [prepared.report_id, item["target"]]},
                    "name": item["name"],
                }
                for item in checks.values()
                if item["status"] != "SKIPPED"
            ]
        result = self.execute(LAUNCH, {"params": params}, timeout=30)["launchRun"]
        if result["__typename"] == "LaunchRunSuccess":
            return result["run"]["runId"]
        if result["__typename"] == "PythonError":
            raise EngineUnavailable(
                "The engine could not confirm submission: " + result["message"]
            )
        message = result.get("message") or "; ".join(
            item["message"] for item in result.get("errors", [])
        )
        raise EngineOperationError(message or result["__typename"])

    def native_run(self, data: dict) -> NativeRun:
        tags = {tag["key"]: tag["value"] for tag in data["tags"]}
        if tags.get("workbench/workspace_id") != self.workspace_id:
            raise EngineOperationError("Run does not belong to this sandbox")
        return NativeRun(
            data["runId"],
            data["status"],
            tags,
            data["startTime"],
            data["endTime"],
            data["creationTime"],
            tuple(tuple(key["path"]) for key in data.get("assetSelection") or []),
        )

    def find_launch(self, launch_id: str) -> list[NativeRun]:
        result = self.execute(
            "query($filter:RunsFilter!){runsOrError(filter:$filter,limit:2){__typename ...on Runs{results{"
            + RUN_FIELDS
            + "}} ...on PythonError{message}}}",
            {
                "filter": {
                    "tags": [
                        {"key": "analyst_launch", "value": launch_id},
                        {"key": "workbench/workspace_id", "value": self.workspace_id},
                    ]
                }
            },
        )["runsOrError"]
        if result["__typename"] != "Runs":
            raise EngineUnavailable("Could not reconcile report submission")
        return [self.native_run(run) for run in result["results"]]

    def get_run(self, run_id: str) -> NativeRun:
        result = self.execute(
            "query($id:ID!){runOrError(runId:$id){__typename ...on Run{"
            + RUN_FIELDS
            + "} ...on PythonError{message}}}",
            {"id": run_id},
        )["runOrError"]
        if result["__typename"] == "RunNotFoundError":
            raise EngineOperationError("Report run was not found")
        if result["__typename"] != "Run":
            raise EngineUnavailable("Could not read report run status")
        return self.native_run(result)

    def events(self, run_id: str, cursor: str | None, limit: int = 100) -> EventPage:
        result = self.execute(
            EVENTS, {"id": run_id, "cursor": cursor, "limit": min(max(limit, 1), 100)}
        )["logsForRun"]
        if result["__typename"] != "EventConnection":
            raise EngineUnavailable("Could not read report run events")
        events = []
        for event in result["events"]:
            item = {
                "message": event.get("message", ""),
                "time": float(event.get("timestamp", "0")) / 1000,
                "level": {
                    "DEBUG": 10,
                    "INFO": 20,
                    "WARNING": 30,
                    "ERROR": 40,
                    "CRITICAL": 50,
                }.get(event.get("level"), 20),
                "step_key": event.get("stepKey"),
                "event_type": event.get("eventType"),
            }
            if item["event_type"] == "STEP_FAILURE" and (
                issue := _failure_issue(event)
            ):
                item["issue"] = issue
            if evaluation := event.get("evaluation"):
                item["check"] = (
                    evaluation["assetKey"]["path"][-1] + ":" + evaluation["checkName"]
                )
                item["passed"] = evaluation["success"]
                item["count"] = next(
                    (
                        m["intValue"]
                        for m in evaluation["metadataEntries"]
                        if m["label"] == "discrepancies"
                    ),
                    None,
                )
            if event.get("assetKey"):
                item["asset_key"] = tuple(event["assetKey"]["path"])
                item["partition"] = event.get("partition")
                entries = event.get("metadataEntries", [])
                fields = {meta["label"]: meta.get("text") for meta in entries}
                for meta in entries:
                    if meta["label"] == "oversized_json_cells" and meta.get("intValue"):
                        item["oversized_json_cells"] = meta["intValue"]
                if fields.get("output_version"):
                    item["output_version"] = fields["output_version"]
                if fields.get("publication"):
                    try:
                        publication = json.loads(fields["publication"])
                    except (ValueError, TypeError):
                        publication = None
                    if isinstance(publication, dict):
                        item["publication"] = publication
                if fields.get("table") and fields.get("table_columns"):
                    try:
                        columns = json.loads(fields["table_columns"])
                    except (TypeError, ValueError):
                        columns = None
                    if isinstance(columns, list) and all(
                        isinstance(c, str) for c in columns
                    ):
                        item["table_schema"] = {
                            "table": fields["table"],
                            "columns": columns,
                        }
                if fields.get("mail_outcome") in {"matched", "no_match"}:
                    item["mail_outcome"] = fields["mail_outcome"]
            if event.get("fileKey"):
                item["log_key"] = (run_id, "compute_logs", event["fileKey"])
            events.append(item)
        return EventPage(events, result["cursor"], result["hasMore"])

    def logs(
        self, log_key: tuple[str, ...], cursor: str | None, limit: int = 24000
    ) -> LogPage:
        result = self.execute(
            "query($key:[String!]!,$cursor:String,$limit:Int){capturedLogs(logKey:$key,cursor:$cursor,limit:$limit){stdout stderr cursor}}",
            {
                "key": list(log_key),
                "cursor": cursor,
                "limit": min(max(limit, 1), 24000),
            },
        )["capturedLogs"]
        return LogPage(
            result.get("stdout") or "", result.get("stderr") or "", result.get("cursor")
        )

    def terminate(self, run_id: str) -> None:
        result = self.execute(
            "mutation($id:String!){terminateRun(runId:$id,terminatePolicy:SAFE_TERMINATE){__typename ...on TerminateRunFailure{message} ...on PythonError{message}}}",
            {"id": run_id},
        )["terminateRun"]
        if result["__typename"] != "TerminateRunSuccess":
            raise EngineOperationError(
                "Could not cancel report: "
                + str(result.get("message", result["__typename"]))
            )

    def recover_stopped_run(self, run_id: str) -> None:
        """Reconcile storage only after the runtime proves the old job has stopped."""
        result = self.execute(
            "mutation($id:String!){terminateRun(runId:$id,terminatePolicy:MARK_AS_CANCELED_IMMEDIATELY){__typename ...on TerminateRunFailure{message} ...on PythonError{message}}}",
            {"id": run_id},
        )["terminateRun"]
        if result["__typename"] != "TerminateRunSuccess":
            raise EngineUnavailable(
                "The stopped report could not be reconciled with the engine"
            )
