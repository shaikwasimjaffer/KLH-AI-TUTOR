from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("COURSES_DIR", str(ROOT / "courses"))
os.environ.setdefault("PROMPTS_DIR", str(ROOT / "prompts"))
os.environ.setdefault("JWT_SECRET", "test-secret-klh-ai-tutor-hierarchy-tests-32!")

from shared.auth_deps import (
    ROLE_PRIORITY,
    TokenUser,
    can_override_resource,
    create_token_pair,
    ensure_can_override,
    has_min_role,
    require_min_role,
    role_priority,
)
from shared.guardrails import safe_filename_rel


def _tok(user_id: str, role: str, courses: list[str]) -> str:
    return create_token_pair(
        {
            "id": user_id,
            "email": f"{user_id}@klh.edu.in",
            "name": user_id.title(),
            "role": role,
            "courses": courses,
        }
    )["access_token"]


class _FakeCollection:
    def __init__(self):
        self.docs: list[dict] = []

    def _match(self, doc: dict, query: dict) -> bool:
        for k, v in query.items():
            if k == "$or":
                if not any(self._match(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                if "$in" in v and doc.get(k) not in v["$in"]:
                    return False
            else:
                value = doc.get(k)
                if value != v and not (isinstance(value, list) and v in value):
                    return False
        return True

    def find(self, query: dict, _proj=None):
        rows = [dict(d) for d in self.docs if self._match(d, query)]
        return _FakeCursor(rows)

    def find_one(self, query: dict, _proj=None):
        for d in self.docs:
            if self._match(d, query):
                return dict(d)
        return None

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        for d in self.docs:
            if self._match(d, query):
                if "$set" in update:
                    d.update(update["$set"])
                return
        if upsert:
            new_doc = {**query, **update.get("$set", {})}
            self.docs.append(new_doc)

    def delete_one(self, query: dict):
        for i, d in enumerate(self.docs):
            if self._match(d, query):
                del self.docs[i]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def insert_one(self, doc: dict):
        self.docs.append(dict(doc))


class _FakeCursor(list):
    def sort(self, key, direction=1):
        if isinstance(key, list):
            for k, d in reversed(key):
                super().sort(key=lambda x: (x.get(k) is None, x.get(k) or ""), reverse=(d == -1))
        else:
            super().sort(key=lambda x: (x.get(key) is None, x.get(key) or ""), reverse=(direction == -1))
        return self

    def limit(self, n: int):
        return _FakeCursor(self[:n])


class _FakeDB:
    def __init__(self):
        self.course_materials = _FakeCollection()
        self.course_locks = _FakeCollection()
        self.lessons = _FakeCollection()
        self.users = _FakeCollection()


def test_role_hierarchy_primitives():
    assert ROLE_PRIORITY["admin"] > ROLE_PRIORITY["faculty"] > ROLE_PRIORITY["student"]
    assert role_priority("admin") == 3
    assert role_priority("faculty") == 2
    assert role_priority("student") == 1
    assert role_priority("unknown") == 0

    assert has_min_role("admin", "faculty") is True
    assert has_min_role("faculty", "faculty") is True
    assert has_min_role("student", "faculty") is False
    assert has_min_role("faculty", "admin") is False

    # Admin overrides everything, even locked
    assert can_override_resource("admin", "admin", locked=True) is True
    assert can_override_resource("admin", "faculty", locked=True) is True
    assert can_override_resource("admin", "student", locked=True) is True

    # Faculty overrides unlocked faculty/student/system, never admin or locked
    assert can_override_resource("faculty", "faculty", locked=False) is True
    assert can_override_resource("faculty", "system", locked=False) is True
    assert can_override_resource("faculty", "admin", locked=False) is False
    assert can_override_resource("faculty", "faculty", locked=True) is False

    # Student only manages own unlocked student resource
    assert can_override_resource("student", "student", actor_id="s1", owner_id="s1") is True
    assert can_override_resource("student", "student", actor_id="s1", owner_id="s2") is False
    assert can_override_resource("student", "faculty", actor_id="s1", owner_id="f1") is False

    faculty_user = TokenUser(sub="f1", email="f@klh.edu.in", name="F", role="faculty", courses=["c1"])
    with pytest.raises(HTTPException) as exc:
        ensure_can_override(faculty_user, "admin", "a1", locked=True, resource_label="lesson")
    assert exc.value.status_code == 403


def test_require_min_role_dependency():
    app = FastAPI()

    @app.get("/staff/{course_id}")
    def staff_only(course_id: str, user: TokenUser = Depends(require_min_role("faculty", course_param="course_id"))):
        return {"role": user.role}

    client = TestClient(app)
    s_tok = _tok("s1", "student", ["c1"])
    f_tok = _tok("f1", "faculty", ["c1"])
    a_tok = _tok("a1", "admin", ["*"])

    assert client.get("/staff/c1").status_code == 401
    assert client.get("/staff/c1", headers={"Authorization": f"Bearer {s_tok}"}).status_code == 403
    assert client.get("/staff/c1", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 200
    assert client.get("/staff/c2", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 403
    assert client.get("/staff/c2", headers={"Authorization": f"Bearer {a_tok}"}).status_code == 200


def test_safe_filename_rel():
    assert safe_filename_rel("../../etc/passwd") == "etc/passwd"
    assert safe_filename_rel("folder\\my notes (1).pdf") == "folder/my_notes__1_.pdf"
    assert safe_filename_rel("") == ""


def test_gateway_material_hierarchy_and_student_visibility(tmp_path: Path):
    # Create an isolated temporary course pack (never mutates real courses/)
    course_dir = tmp_path / "test-hierarchy-course"
    (course_dir / "sources").mkdir(parents=True)
    (course_dir / "course.yaml").write_text(
        "id: test-hierarchy-course\ntitle: Hierarchy Test\nsdp_no: 2\ncluster: Health\nnotice: Educational only.\n",
        encoding="utf-8",
    )
    fake_db = _FakeDB()
    fake_ingest = AsyncMock(return_value={"indexed": True, "chunks_indexed": 4, "files_indexed": 1})

    import services.gateway.main as gw

    s_tok = _tok("s1", "student", ["test-hierarchy-course"])
    f_tok = _tok("f1", "faculty", ["test-hierarchy-course"])
    a_tok = _tok("a1", "admin", ["*"])

    with (
        patch.object(gw, "get_mongo_db", return_value=fake_db),
        patch.object(gw, "_trigger_rag_ingest", fake_ingest),
        patch.dict(os.environ, {"COURSES_DIR": str(tmp_path)}),
    ):
        client = TestClient(gw.app)

        # Admin uploads official locked/pinned material
        r_admin = client.post(
            "/api/courses/test-hierarchy-course/sources",
            headers={"Authorization": f"Bearer {a_tok}"},
            data={"title": "Official Syllabus", "description": "Read first", "category": "syllabus"},
            files={"file": ("official.txt", b"Admin official syllabus content.", "text/plain")},
        )
        assert r_admin.status_code == 200
        assert r_admin.json()["priority"] == 3
        assert r_admin.json()["locked"] is True
        assert r_admin.json()["pinned"] is True
        assert r_admin.json()["indexed"] is True

        # Student tries to upload -> 403
        assert (
            client.post(
                "/api/courses/test-hierarchy-course/sources",
                headers={"Authorization": f"Bearer {s_tok}"},
                files={"file": ("hack.txt", b"nope", "text/plain")},
            ).status_code
            == 403
        )

        # Faculty uploads material -> succeeds (priority 2, unlocked)
        r_fac = client.post(
            "/api/courses/test-hierarchy-course/sources",
            headers={"Authorization": f"Bearer {f_tok}"},
            data={"title": "Lecture 1 Notes", "category": "lecture_notes"},
            files={"file": ("lecture1.txt", b"Faculty lecture notes.", "text/plain")},
        )
        assert r_fac.status_code == 200
        assert r_fac.json()["priority"] == 2
        assert r_fac.json()["locked"] is False

        # Faculty cannot pin/lock their own upload -> 403
        assert (
            client.put(
                "/api/courses/test-hierarchy-course/sources/lecture1.txt/meta",
                headers={"Authorization": f"Bearer {f_tok}"},
                json={"pinned": True},
            ).status_code
            == 403
        )

        # Student sees Admin Official ABOVE Faculty in Student Dashboard list, and can download!
        r_list = client.get(
            "/api/courses/test-hierarchy-course/sources",
            headers={"Authorization": f"Bearer {s_tok}"},
        )
        assert r_list.status_code == 200
        sources = r_list.json()["sources"]
        assert len(sources) == 2
        assert sources[0]["name"] == "official.txt"
        assert sources[1]["name"] == "lecture1.txt"

        r_dl = client.get(
            "/api/courses/test-hierarchy-course/sources/official.txt",
            headers={"Authorization": f"Bearer {s_tok}"},
        )
        assert r_dl.status_code == 200
        assert b"Admin official syllabus" in r_dl.content

        # Faculty CANNOT overwrite or delete Admin-locked material -> 403
        assert (
            client.post(
                "/api/courses/test-hierarchy-course/sources",
                headers={"Authorization": f"Bearer {f_tok}"},
                files={"file": ("official.txt", b"overwritten", "text/plain")},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                "/api/courses/test-hierarchy-course/sources/official.txt",
                headers={"Authorization": f"Bearer {f_tok}"},
            ).status_code
            == 403
        )

        # Faculty cannot strip mandatory notice in course.yaml -> 403
        assert (
            client.put(
                "/api/courses/test-hierarchy-course/yaml",
                headers={"Authorization": f"Bearer {f_tok}"},
                json={"yaml_content": "id: test-hierarchy-course\ntitle: X\nsdp_no: 2\ncluster: Health\nnotice: null\n"},
            ).status_code
            == 403
        )

        # Invalid YAML returns 400 cleanly (not 500)
        assert (
            client.put(
                "/api/courses/test-hierarchy-course/yaml",
                headers={"Authorization": f"Bearer {a_tok}"},
                json={"yaml_content": "id: [unclosed bracket\n"},
            ).status_code
            == 400
        )

        config = course_dir / "course.yaml"
        original = config.read_bytes()
        invalid = client.put(
            "/api/courses/test-hierarchy-course/yaml",
            headers={"Authorization": f"Bearer {a_tok}"},
            json={"yaml_content": "title: Invalid\ntopics: not a list\n"},
        )
        assert invalid.status_code == 400
        assert config.read_bytes() == original

        # Admin locks YAML -> faculty gets 403
        assert (
            client.post(
                "/api/admin/courses/test-hierarchy-course/lock",
                headers={"Authorization": f"Bearer {a_tok}"},
                json={"yaml_locked": True},
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/courses/test-hierarchy-course/yaml",
                headers={"Authorization": f"Bearer {f_tok}"},
                json={"yaml_content": "id: test-hierarchy-course\ntitle: Updated\nsdp_no: 2\ncluster: Health\nnotice: Keep.\n"},
            ).status_code
            == 403
        )

        # Faculty CAN delete own unlocked material; Admin CAN delete Admin-locked material
        assert (
            client.delete(
                "/api/courses/test-hierarchy-course/sources/lecture1.txt",
                headers={"Authorization": f"Bearer {f_tok}"},
            ).status_code
            == 200
        )
        assert (
            client.delete(
                "/api/courses/test-hierarchy-course/sources/official.txt",
                headers={"Authorization": f"Bearer {a_tok}"},
            ).status_code
            == 200
        )


def test_eval_reports_require_cited_pdf_page_and_current_questions(tmp_path: Path):
    pytest.importorskip("bs4")
    pytest.importorskip("pymongo")
    import services.rag.main as rag

    course_id = "eval-qa"
    course = tmp_path / course_id
    eval_dir = course / "eval"
    eval_dir.mkdir(parents=True)
    (course / "course.yaml").write_text("title: Evaluation QA\n", encoding="utf-8")
    questions = eval_dir / "questions.jsonl"
    row = {"question": "What is on this page?", "expected_file": "notes.pdf", "expected_page": 2}
    questions.write_text(json.dumps(row) + "\n", encoding="utf-8")
    chunk = {"file": "notes.pdf", "page": 1, "score": 0.9}
    db = SimpleNamespace(eval_reports=_FakeCollection())
    headers = {"Authorization": f"Bearer {_tok('eval-admin', 'admin', ['*'])}"}

    with (
        patch.dict(os.environ, {"COURSES_DIR": str(tmp_path)}),
        patch.object(rag, "get_db", return_value=db),
        patch.object(rag, "retrieve_chunks", return_value=[chunk]),
    ):
        client = TestClient(rag.app)
        response = client.post(f"/rag/eval/{course_id}", headers=headers)
        assert response.status_code == 200
        assert response.json()["hit_rate_at_5"] == 0
        assert response.json()["mrr"] == 0
        assert len(client.get("/rag/eval", headers=headers).json()["reports"]) == 1

        row["expected_page"] = 1
        questions.write_text(json.dumps(row) + "\n", encoding="utf-8")
        assert client.get("/rag/eval", headers=headers).json()["reports"] == []
        updated = client.post(f"/rag/eval/{course_id}", headers=headers).json()
        assert updated["hit_rate_at_5"] == 1
        assert updated["mrr"] == 1


def test_teach_lesson_hierarchy_and_publish_guards():
    pytest.importorskip("pptx")
    import services.teach.main as teach

    fake_db = _FakeDB()
    fake_db.lessons.insert_one(
        {
            "lesson_id": "l_admin",
            "course_id": "sdp41-sql-query-coach",
            "topic": "Official SQL",
            "level": "beginner",
            "status": "draft",
            "slides": [{"n": 1, "layout": "title", "title": "SQL", "bullets": []}],
            "created_by": "a1",
            "created_by_role": "admin",
            "priority": 3,
            "locked": True,
            "pinned": True,
        }
    )
    fake_db.lessons.insert_one(
        {
            "lesson_id": "l_building",
            "course_id": "sdp41-sql-query-coach",
            "topic": "Unfinished",
            "level": "beginner",
            "status": "building",
            "slides": [],
            "created_by": "f1",
            "created_by_role": "faculty",
            "priority": 2,
            "locked": False,
        }
    )

    f_tok = _tok("f1", "faculty", ["sdp41-sql-query-coach"])
    a_tok = _tok("a1", "admin", ["*"])

    with patch.object(teach, "get_db", return_value=fake_db):
        client = TestClient(teach.app)

        # Faculty cannot publish, unpublish, or delete Admin lesson
        assert client.post("/teach/lessons/l_admin/publish", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 403
        assert client.post("/teach/lessons/l_admin/unpublish", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 403
        assert client.delete("/teach/lessons/l_admin", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 403

        # Cannot publish building lesson with 0 slides
        assert client.post("/teach/lessons/l_building/publish", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 400

        # Admin CAN publish and unpublish Admin lesson
        r_pub = client.post("/teach/lessons/l_admin/publish", headers={"Authorization": f"Bearer {a_tok}"})
        assert r_pub.status_code == 200 and r_pub.json()["status"] == "published"

        r_unpub = client.post("/teach/lessons/l_admin/unpublish", headers={"Authorization": f"Bearer {a_tok}"})
        assert r_unpub.status_code == 200 and r_unpub.json()["status"] == "draft"


def test_auth_course_students_roster_hierarchy():
    pytest.importorskip("bcrypt")
    import services.auth.main as auth_svc

    fake_db = _FakeDB()
    fake_db.users.insert_one(
        {
            "id": "stu_1",
            "email": "stu1@klh.edu.in",
            "name": "Alice Student",
            "role": "student",
            "courses": ["sdp41-sql-query-coach"],
            "is_active": True,
        }
    )
    fake_db.users.insert_one(
        {
            "id": "fac_1",
            "email": "fac1@klh.edu.in",
            "name": "Prof Bob",
            "role": "faculty",
            "courses": ["sdp41-sql-query-coach"],
            "is_active": True,
        }
    )

    s_tok = _tok("stu_1", "student", ["sdp41-sql-query-coach"])
    f_tok = _tok("fac_1", "faculty", ["sdp41-sql-query-coach"])
    a_tok = _tok("adm_1", "admin", ["*"])

    with patch.object(auth_svc, "get_db", return_value=fake_db):
        client = TestClient(auth_svc.app)
        assert client.get("/auth/courses/sdp41-sql-query-coach/students", headers={"Authorization": f"Bearer {s_tok}"}).status_code == 403
        assert client.get("/auth/courses/sdp42-genai-ml-tutor/students", headers={"Authorization": f"Bearer {f_tok}"}).status_code == 403

        r_fac = client.get("/auth/courses/sdp41-sql-query-coach/students", headers={"Authorization": f"Bearer {f_tok}"})
        assert r_fac.status_code == 200
        assert len(r_fac.json()["students"]) == 1
        assert r_fac.json()["faculty"] == []

        r_adm = client.get("/auth/courses/sdp41-sql-query-coach/students", headers={"Authorization": f"Bearer {a_tok}"})
        assert r_adm.status_code == 200
        assert len(r_adm.json()["students"]) == 1
        assert len(r_adm.json()["faculty"]) == 1
