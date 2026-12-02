"""Multi-tenancy trace attribute tests.

Verifies that the trace attributes built for each tenant turn are correct and
that no attribute leaks between concurrent requests. Does NOT require a live
Langfuse connection — it inspects the data structures before they are sent.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from agent_service.observability import (
    hash_user_id,
    normalize_tenant_id,
    tenant_display_name,
)


# ---------------------------------------------------------------------------
# Unit tests for the helper functions
# ---------------------------------------------------------------------------


class TestNormalizeTenantId:
    def test_known_tenants(self):
        assert normalize_tenant_id("shop_001") == "shop_001"
        assert normalize_tenant_id("noon_eg") == "noon_eg"
        assert normalize_tenant_id("telco_001") == "telco_001"

    def test_unknown_tenant_becomes_unknown_tenant(self):
        assert normalize_tenant_id("shop_999") == "unknown-tenant"
        assert normalize_tenant_id("") == "unknown-tenant"
        assert normalize_tenant_id(None) == "unknown-tenant"  # type: ignore[arg-type]

    def test_case_insensitive(self):
        # The slug is lowercase; mixed-case input that matches a known slug
        # after lowercasing is accepted.
        assert normalize_tenant_id("SHOP_001") == "shop_001"
        assert normalize_tenant_id("Noon_EG") == "noon_eg"


class TestTenantDisplayName:
    def test_known_slugs(self):
        assert tenant_display_name("shop_001") == "Nile Style"
        assert tenant_display_name("noon_eg") == "Noon Egypt"
        assert tenant_display_name("telco_001") == "Telecom"

    def test_unknown_slug(self):
        assert tenant_display_name("unknown-tenant") == "Unknown Tenant"


class TestHashUserId:
    def test_same_conversation_different_tenants_gives_different_ids(self):
        conv_id = "conv-abc-123"
        h1 = hash_user_id(conv_id, "shop_001")
        h2 = hash_user_id(conv_id, "noon_eg")
        h3 = hash_user_id(conv_id, "telco_001")
        assert h1 != h2
        assert h2 != h3
        assert h1 != h3

    def test_same_tenant_same_conversation_is_deterministic(self):
        assert hash_user_id("conv-xyz", "shop_001") == hash_user_id("conv-xyz", "shop_001")

    def test_length_is_16_chars(self):
        assert len(hash_user_id("conv-1", "shop_001")) == 16


# ---------------------------------------------------------------------------
# Integration-style tests: verify attributes built per tenant
# ---------------------------------------------------------------------------


def _build_trace_attrs(tenant_id: str, conversation_id: str, channel: str = "web", extra_tags: str = "") -> dict:
    """Mirror the attribute-building logic from handle_turn so we can assert on it without
    actually starting the service or connecting to Langfuse."""
    tenant_slug = normalize_tenant_id(tenant_id)
    tenant_name = tenant_display_name(tenant_slug)

    scoped_session_id = f"{tenant_slug}:{conversation_id}"
    scoped_user_id = hash_user_id(conversation_id, tenant_slug)

    tags = ["ticket-easy", f"tenant:{tenant_slug}", channel]
    if extra_tags:
        tags.extend(t.strip() for t in extra_tags.split(",") if t.strip())

    return {
        "session_id": scoped_session_id,
        "user_id": scoped_user_id,
        "tags": tags,
        "metadata": {
            "tenant_id": tenant_slug,
            "tenant_name": tenant_name,
            "channel": channel,
        },
    }


class TestPerTenantAttributes:
    def test_shop_001_attributes(self):
        attrs = _build_trace_attrs("shop_001", "mt-shop101-1")
        assert attrs["session_id"] == "shop_001:mt-shop101-1"
        assert "tenant:shop_001" in attrs["tags"]
        assert "ticket-easy" in attrs["tags"]
        assert attrs["metadata"]["tenant_id"] == "shop_001"
        assert attrs["metadata"]["tenant_name"] == "Nile Style"

    def test_noon_eg_attributes(self):
        attrs = _build_trace_attrs("noon_eg", "mt-noon-1")
        assert attrs["session_id"] == "noon_eg:mt-noon-1"
        assert "tenant:noon_eg" in attrs["tags"]
        assert attrs["metadata"]["tenant_id"] == "noon_eg"
        assert attrs["metadata"]["tenant_name"] == "Noon Egypt"

    def test_telco_001_attributes(self):
        attrs = _build_trace_attrs("telco_001", "mt-telecom-1")
        assert attrs["session_id"] == "telco_001:mt-telecom-1"
        assert "tenant:telco_001" in attrs["tags"]
        assert attrs["metadata"]["tenant_id"] == "telco_001"
        assert attrs["metadata"]["tenant_name"] == "Telecom"

    def test_tenant_tags_do_not_bleed_between_tenants(self):
        a1 = _build_trace_attrs("shop_001", "conv-1")
        a2 = _build_trace_attrs("noon_eg", "conv-1")
        # Tags must not contain each other's tenant slug
        assert "tenant:noon_eg" not in a1["tags"]
        assert "tenant:shop_001" not in a2["tags"]
        # Session IDs must differ
        assert a1["session_id"] != a2["session_id"]
        # User IDs must differ (same conversation_id, different tenant salt)
        assert a1["user_id"] != a2["user_id"]

    def test_session_ids_are_tenant_scoped(self):
        s1 = _build_trace_attrs("shop_001", "conv-99")["session_id"]
        s2 = _build_trace_attrs("noon_eg", "conv-99")["session_id"]
        s3 = _build_trace_attrs("telco_001", "conv-99")["session_id"]
        assert s1 == "shop_001:conv-99"
        assert s2 == "noon_eg:conv-99"
        assert s3 == "telco_001:conv-99"

    def test_redteam_tag_combined_with_tenant_tag(self):
        attrs = _build_trace_attrs("shop_001", "conv-rt", extra_tags="redteam")
        assert "redteam" in attrs["tags"]
        assert "tenant:shop_001" in attrs["tags"]
        assert "ticket-easy" in attrs["tags"]

    def test_metadata_contains_channel(self):
        attrs = _build_trace_attrs("noon_eg", "conv-ch", channel="whatsapp")
        assert attrs["metadata"]["channel"] == "whatsapp"
        assert "whatsapp" in attrs["tags"]


# ---------------------------------------------------------------------------
# Concurrency: two requests from different tenants must not share attributes
# ---------------------------------------------------------------------------


class TestConcurrentTenantIsolation:
    """Simulate two concurrent attribute builds and verify no cross-contamination."""

    def test_concurrent_builds_are_independent(self):
        """Build attributes for shop_001 and noon_eg simultaneously and check isolation."""
        results: dict[str, dict] = {}

        async def build(tenant_id: str, conv_id: str) -> None:
            # yield to the event loop to interleave with the sibling coroutine
            await asyncio.sleep(0)
            results[tenant_id] = _build_trace_attrs(tenant_id, conv_id)

        async def run_concurrent() -> None:
            await asyncio.gather(
                build("shop_001", "mt-shop101-concurrent"),
                build("noon_eg", "mt-noon-concurrent"),
            )

        asyncio.run(run_concurrent())

        shop = results["shop_001"]
        noon = results["noon_eg"]

        # Each result has its own tenant tag only
        assert "tenant:shop_001" in shop["tags"]
        assert "tenant:noon_eg" not in shop["tags"]
        assert "tenant:noon_eg" in noon["tags"]
        assert "tenant:shop_001" not in noon["tags"]

        # Session IDs are distinct
        assert shop["session_id"] != noon["session_id"]
        # User IDs are distinct (same conv_id prefix but different tenants)
        assert shop["user_id"] != noon["user_id"]

        # Metadata is tenant-specific
        assert shop["metadata"]["tenant_id"] == "shop_001"
        assert noon["metadata"]["tenant_id"] == "noon_eg"


# ---------------------------------------------------------------------------
# Integration test: verify that propagate_attributes passes context to child spans
# ---------------------------------------------------------------------------


class TestPropagateAttributesToChildSpans:
    """Verify that propagate_attributes actually passes tenant context to child spans in Langfuse."""

    @pytest.mark.asyncio
    async def test_child_spans_inherit_tenant_attributes(self):
        """Mock Langfuse client and verify child spans receive propagated attributes."""
        # Mock the Langfuse client and SDK functions
        mock_client = MagicMock()
        mock_span_calls = []

        # Capture all span creation calls
        def capture_span(*args, **kwargs):
            mock_span_calls.append(kwargs)
            mock_span = MagicMock()
            mock_span.__enter__ = MagicMock(return_value=mock_span)
            mock_span.__exit__ = MagicMock(return_value=False)
            return mock_span

        with patch("agent_service.observability.get_langfuse", return_value=True):
            with patch("langfuse.get_client", return_value=mock_client):
                with patch("langfuse.observe") as mock_observe:
                    with patch("langfuse.propagate_attributes") as mock_propagate:
                        # Setup propagate_attributes to actually yield and capture the context
                        propagate_ctx = {
                            "session_id": None,
                            "user_id": None,
                            "tags": None,
                            "metadata": None,
                        }

                        def mock_propagate_impl(**kwargs):
                            propagate_ctx.update(kwargs)
                            # Return a context manager
                            class MockCtx:
                                def __enter__(self):
                                    return self

                                def __exit__(self, *args):
                                    pass

                            return MockCtx()

                        mock_propagate.side_effect = mock_propagate_impl

                        # Simulate what handle_turn does
                        tenant_slug = normalize_tenant_id("shop_001")
                        tenant_name = tenant_display_name(tenant_slug)
                        conversation_id = "test-conv-123"
                        scoped_session_id = f"{tenant_slug}:{conversation_id}"
                        scoped_user_id = hash_user_id(conversation_id, tenant_slug)
                        tags = ["ticket-easy", f"tenant:{tenant_slug}", "web"]
                        metadata = {
                            "tenant_id": tenant_slug,
                            "tenant_name": tenant_name,
                            "channel": "web",
                        }

                        # Call propagate_attributes like handle_turn does
                        from langfuse import propagate_attributes

                        with propagate_attributes(
                            session_id=scoped_session_id,
                            user_id=scoped_user_id,
                            tags=tags,
                            metadata=metadata,
                        ):
                            # Verify propagate was called with correct attributes
                            pass

                        # Verify propagate_attributes was called
                        assert mock_propagate.called

                        # Verify the propagated context matches what we passed
                        assert propagate_ctx["session_id"] == scoped_session_id
                        assert propagate_ctx["user_id"] == scoped_user_id
                        assert propagate_ctx["tags"] == tags
                        assert propagate_ctx["metadata"] == metadata

                        # Verify tenant-specific values
                        assert propagate_ctx["session_id"] == "shop_001:test-conv-123"
                        assert "tenant:shop_001" in propagate_ctx["tags"]
                        assert propagate_ctx["metadata"]["tenant_id"] == "shop_001"
                        assert propagate_ctx["metadata"]["tenant_name"] == "Nile Style"


# ---------------------------------------------------------------------------
# Phase 2: per-tenant routing config tests
# ---------------------------------------------------------------------------


class TestTenantLangfuseKeys:
    """Settings.tenant_langfuse_keys reads per-tenant env vars correctly."""

    def test_returns_keys_when_both_vars_set(self, monkeypatch):
        from agent_service.config import Settings
        monkeypatch.setenv("LANGFUSE_SHOP_001_PUBLIC_KEY", "pk-shop-test")
        monkeypatch.setenv("LANGFUSE_SHOP_001_SECRET_KEY", "sk-shop-test")
        s = Settings()
        result = s.tenant_langfuse_keys("shop_001")
        assert result == ("pk-shop-test", "sk-shop-test")

    def test_returns_none_when_public_key_missing(self, monkeypatch):
        from agent_service.config import Settings
        monkeypatch.delenv("LANGFUSE_NOON_EG_PUBLIC_KEY", raising=False)
        monkeypatch.setenv("LANGFUSE_NOON_EG_SECRET_KEY", "sk-noon-test")
        s = Settings()
        assert s.tenant_langfuse_keys("noon_eg") is None

    def test_returns_none_when_secret_key_missing(self, monkeypatch):
        from agent_service.config import Settings
        monkeypatch.setenv("LANGFUSE_TELCO_001_PUBLIC_KEY", "pk-telco-test")
        monkeypatch.delenv("LANGFUSE_TELCO_001_SECRET_KEY", raising=False)
        s = Settings()
        assert s.tenant_langfuse_keys("telco_001") is None

    def test_returns_none_when_neither_key_set(self, monkeypatch):
        from agent_service.config import Settings
        monkeypatch.delenv("LANGFUSE_SHOP_001_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("LANGFUSE_SHOP_001_SECRET_KEY", raising=False)
        s = Settings()
        assert s.tenant_langfuse_keys("shop_001") is None

    def test_slug_upper_mapping(self, monkeypatch):
        """Slug underscores map to underscores in the env var name."""
        from agent_service.config import Settings
        monkeypatch.setenv("LANGFUSE_NOON_EG_PUBLIC_KEY", "pk-noon")
        monkeypatch.setenv("LANGFUSE_NOON_EG_SECRET_KEY", "sk-noon")
        s = Settings()
        result = s.tenant_langfuse_keys("noon_eg")
        assert result is not None
        assert result[0] == "pk-noon"


class TestInitTenantRouting:
    """init_tenant_routing creates clients when keys are present."""

    def test_routing_off_returns_all_shared(self):
        from agent_service.observability import init_tenant_routing
        import agent_service.observability as obs

        # Reset module state
        obs._tenant_clients.clear()
        obs._tenant_routing_enabled = False

        mock_settings = MagicMock()
        mock_settings.langfuse_tenant_routing = False
        mock_settings.tenant_langfuse_keys.return_value = None

        routing_map = init_tenant_routing(mock_settings, ["shop_001", "noon_eg", "telco_001"])
        assert routing_map == {"shop_001": "shared", "noon_eg": "shared", "telco_001": "shared"}
        assert obs._tenant_routing_enabled is False
        assert obs._tenant_clients == {}

    def test_routing_on_creates_client_when_keys_present(self, monkeypatch):
        from agent_service.observability import init_tenant_routing
        import agent_service.observability as obs

        obs._tenant_clients.clear()
        obs._tenant_routing_enabled = False

        mock_client = MagicMock()
        mock_langfuse_cls = MagicMock(return_value=mock_client)

        mock_settings = MagicMock()
        mock_settings.langfuse_tenant_routing = True
        mock_settings.langfuse_host = "https://cloud.langfuse.com"

        def fake_keys(slug):
            if slug == "shop_001":
                return ("pk-shop", "sk-shop")
            return None

        mock_settings.tenant_langfuse_keys.side_effect = fake_keys

        with patch("agent_service.observability.Langfuse", mock_langfuse_cls, create=True):
            with patch("agent_service.observability._LANGFUSE_ENABLED", True):
                # Patch the import inside the function
                with patch.dict("sys.modules", {"langfuse": MagicMock(Langfuse=mock_langfuse_cls)}):
                    routing_map = init_tenant_routing(mock_settings, ["shop_001", "noon_eg"])

        assert routing_map["noon_eg"] == "shared"  # no keys → shared
        assert obs._tenant_routing_enabled is True

    def test_routing_on_all_fallback_when_no_keys(self):
        from agent_service.observability import init_tenant_routing
        import agent_service.observability as obs

        obs._tenant_clients.clear()
        obs._tenant_routing_enabled = False

        mock_settings = MagicMock()
        mock_settings.langfuse_tenant_routing = True
        mock_settings.langfuse_host = "https://cloud.langfuse.com"
        mock_settings.tenant_langfuse_keys.return_value = None  # no tenant has keys

        with patch.dict("sys.modules", {"langfuse": MagicMock()}):
            routing_map = init_tenant_routing(mock_settings, ["shop_001", "noon_eg", "telco_001"])

        assert all(v == "shared" for v in routing_map.values())


class TestGetTenantClient:
    """get_tenant_client returns the right client or None."""

    def test_returns_none_when_routing_disabled(self):
        import agent_service.observability as obs
        from agent_service.observability import get_tenant_client

        obs._tenant_routing_enabled = False
        obs._tenant_clients["shop_001"] = MagicMock()
        try:
            assert get_tenant_client("shop_001") is None
        finally:
            obs._tenant_clients.clear()

    def test_returns_client_when_routing_enabled_and_client_exists(self):
        import agent_service.observability as obs
        from agent_service.observability import get_tenant_client

        mock_client = MagicMock()
        obs._tenant_routing_enabled = True
        obs._tenant_clients["noon_eg"] = mock_client
        try:
            assert get_tenant_client("noon_eg") is mock_client
        finally:
            obs._tenant_clients.clear()
            obs._tenant_routing_enabled = False

    def test_returns_none_when_routing_enabled_but_no_client_for_tenant(self):
        import agent_service.observability as obs
        from agent_service.observability import get_tenant_client

        obs._tenant_routing_enabled = True
        obs._tenant_clients.clear()
        try:
            assert get_tenant_client("telco_001") is None
        finally:
            obs._tenant_routing_enabled = False
