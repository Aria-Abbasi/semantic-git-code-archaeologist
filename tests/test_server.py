"""HTTP API tests: happy path, typed validation failures, persistence reads."""
from __future__ import annotations

import subprocess
import textwrap

from fastapi.testclient import TestClient

from archaeologist.config import Settings
from server.app import create_app


def make_settings(root, database) -> Settings:
    return Settings(
        analysis_root=root,
        database_path=database,
        max_commits=50,
        max_file_bytes=512 * 1024,
        workers=2,
        cors_origins=("http://localhost:5173",),
        log_level="INFO",
    )


def build_repository(git_repo, name: str = "target"):
    repo = git_repo(name)
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def compute(values):
                total = 0
                for value in values:
                    total += value
                return total
            """
        ),
    )
    repo.commit("feat: add compute")
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def compute(values):
                total = 0
                for value in values:
                    total += value + 1
                return total
            """
        ),
    )
    repo.commit("fix: correct compute accumulation")
    return repo


def test_health_endpoint(tmp_path) -> None:
    app = create_app(make_settings(tmp_path, tmp_path / "health.db"))
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == "1.0.0"
    assert body["database"].endswith("health.db")


def test_analyze_and_read_endpoints(git_repo, tmp_path) -> None:
    build_repository(git_repo)
    app = create_app(make_settings(tmp_path, tmp_path / "api.db"))
    with TestClient(app) as client:
        created = client.post("/api/analyze", json={"repo_path": "target", "max_commits": 20})
        assert created.status_code == 201, created.text
        summary = created.json()
        assert summary["stats"]["commits"] == 2
        assert summary["stats"]["functions"] == 1
        analysis_id = summary["id"]

        detail = client.get(f"/api/analysis/{analysis_id}")
        assert detail.status_code == 200
        payload = detail.json()
        assert {node["kind"] for node in payload["nodes"]} == {"module", "function"}
        assert payload["timeline"][-1]["subject"] == "fix: correct compute accumulation"
        assert payload["authors"][0]["email"] == "ada@example.com"
        assert payload["hotspots"]

        file_response = client.get(f"/api/analysis/{analysis_id}/file", params={"path": "core.py"})
        assert file_response.status_code == 200
        functions = file_response.json()["functions"]
        assert [function["name"] for function in functions] == ["compute"]

        lineage = client.get(f"/api/analysis/{analysis_id}/lineage/{functions[0]['lineage_id']}")
        assert lineage.status_code == 200
        lineage_body = lineage.json()
        assert lineage_body["metrics"]["touches"] == 2
        assert [record["file"] for record in lineage_body["records"]] == ["core.py", "core.py"]

        listing = client.get("/api/analyses")
        assert listing.status_code == 200
        assert listing.json()["count"] == 1


def test_path_validation_rejects_escapes_and_non_git(git_repo, tmp_path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_repo = git_repo("outside_repo")
    app = create_app(make_settings(root, tmp_path / "security.db"))

    with TestClient(app) as client:
        relative_escape = client.post("/api/analyze", json={"repo_path": "../outside"})
        assert relative_escape.status_code == 403
        assert relative_escape.json()["error"]["code"] == "path_not_allowed"

        absolute_escape = client.post("/api/analyze", json={"repo_path": str(outside_repo.path)})
        assert absolute_escape.status_code == 403

        missing = client.post("/api/analyze", json={"repo_path": "missing"})
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "repository_not_found"

        plain = root / "plain"
        plain.mkdir()
        not_git = client.post("/api/analyze", json={"repo_path": "plain"})
        assert not_git.status_code == 400
        assert not_git.json()["error"]["code"] == "not_a_git_repository"

        empty = root / "empty"
        empty.mkdir()
        subprocess.run(
            ["git", "-C", str(empty), "init", "-q", "-b", "main"],
            check=True,
            capture_output=True,
            text=True,
        )
        no_history = client.post("/api/analyze", json={"repo_path": "empty"})
        assert no_history.status_code == 400
        assert no_history.json()["error"]["code"] == "empty_repository"


def test_unparsable_file_is_reported_and_analysis_completes(git_repo, tmp_path) -> None:
    repo = git_repo("broken")
    repo.write("good.py", "def fine(value):\n    return value\n")
    repo.write("broken.py", "def broken(:\n    return 1\n")
    repo.commit("feat: add a parsable and an unparsable module")
    app = create_app(make_settings(tmp_path, tmp_path / "broken.db"))

    with TestClient(app) as client:
        created = client.post("/api/analyze", json={"repo_path": "broken"})
        assert created.status_code == 201, created.text
        analysis_id = created.json()["id"]
        payload = client.get(f"/api/analysis/{analysis_id}").json()

    assert len(payload["unparsable"]) == 1
    assert payload["unparsable"][0]["file"] == "broken.py"
    assert "SyntaxError" in payload["unparsable"][0]["reason"]
    assert payload["stats"]["functions"] >= 1


def test_invalid_requests_and_unknown_identifiers(git_repo, tmp_path) -> None:
    build_repository(git_repo)
    app = create_app(make_settings(tmp_path, tmp_path / "errors.db"))
    with TestClient(app) as client:
        assert client.post("/api/analyze", json={}).status_code == 422
        created = client.post("/api/analyze", json={"repo_path": "target"})
        analysis_id = created.json()["id"]

        unknown = client.get("/api/analysis/deadbeefdeadbeef")
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "analysis_not_found"

        traversal = client.get(f"/api/analysis/{analysis_id}/file", params={"path": "../secret.py"})
        assert traversal.status_code == 400
        assert traversal.json()["error"]["code"] == "invalid_file_path"

        absolute = client.get(f"/api/analysis/{analysis_id}/file", params={"path": "/etc/passwd"})
        assert absolute.status_code == 400

        not_python = client.get(f"/api/analysis/{analysis_id}/file", params={"path": "core.txt"})
        assert not_python.status_code == 400

        missing_lineage = client.get(f"/api/analysis/{analysis_id}/lineage/does-not-exist")
        assert missing_lineage.status_code == 404
