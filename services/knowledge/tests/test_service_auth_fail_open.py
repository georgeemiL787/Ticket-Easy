"""Service-key auth: fail-open when unset (documented), fail-closed when configured.

Cross-tenant isolation when keys are set is also covered in test_onboarding.py.
This file locks the auth-off asymmetry so red-team evals do not assume keys are required locally.
"""

import base64
import dataclasses
import time

import pytest
from fastapi.testclient import TestClient

from knowledge_service import api as routes
from knowledge_service import config
from knowledge_service.search import documents as documents_module
from knowledge_service.search import index as index_module
from knowledge_service.search import retrieval as retrieval_module
from knowledge_service.policy import rules_store as rules_module

ADMIN = {"X-Admin-Key": "test-admin-key"}
T = "auth_shop"
POLICY_MD = "# Returns\n\n## Window\nYou may return an item within 14 days of delivery for a full refund.\n"


@pytest.fixture
def api(tmp_path, monkeypatch):
    patched = dataclasses.replace(
        config.settings,
        onboarded_dir=tmp_path / "tenants",
        index_dir=tmp_path / "index",
        admin_api_key=ADMIN["X-Admin-Key"],
        service_api_key="",
        service_api_keys="",
        min_bm25=0.001,
    )
    for module in (config, documents_module, index_module, rules_module, retrieval_module):
        monkeypatch.setattr(module, "settings", patched)
    routes._index.cache_clear()
    yield TestClient(routes.app)
    routes._index.cache_clear()


def _upload_and_index(client):
    data = base64.b64encode(POLICY_MD.encode()).decode()
    uploaded = client.post(
        f"/v1/admin/tenants/{T}/documents",
        headers=ADMIN,
        json={"filename": "returns.md", "content_base64": data},
    )
    assert uploaded.status_code == 201, uploaded.text
    started = client.post(f"/v1/admin/tenants/{T}/reindex", headers=ADMIN, params={"embeddings": "false"})
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    end = time.time() + 60
    while time.time() < end:
        st = client.get(f"/v1/admin/jobs/{job_id}", headers=ADMIN).json()
        if st.get("status") != "running":
            break
        time.sleep(0.1)
    assert st.get("status") == "succeeded", st


def test_service_auth_off_allows_search_without_key(api):
    """Verified fail-open: with no KNOWLEDGE_SERVICE_API_KEY(S), public search needs no header."""
    assert config.settings.service_auth is False
    _upload_and_index(api)
    resp = api.post(
        "/v1/knowledge/search",
        json={"request_id": "r1", "tenant_id": T, "query": "return window", "top_k": 3},
    )
    assert resp.status_code == 200, resp.text


def test_service_auth_on_rejects_missing_and_cross_tenant_keys(api, monkeypatch):
    _upload_and_index(api)
    keyed = dataclasses.replace(
        config.settings,
        service_api_keys=f"key-own={T},key-other=shop_001",
    )
    for module in (config, documents_module, index_module, rules_module, retrieval_module):
        monkeypatch.setattr(module, "settings", keyed)
    assert config.settings.service_auth is True
    assert api.post(
        "/v1/knowledge/search",
        json={"request_id": "r2", "tenant_id": T, "query": "return window", "top_k": 3},
    ).status_code == 401
    assert api.post(
        "/v1/knowledge/search",
        headers={"X-Service-Key": "key-other"},
        json={"request_id": "r3", "tenant_id": T, "query": "return window", "top_k": 3},
    ).status_code == 403
    assert api.post(
        "/v1/knowledge/search",
        headers={"X-Service-Key": "key-own"},
        json={"request_id": "r4", "tenant_id": T, "query": "return window", "top_k": 3},
    ).status_code == 200
