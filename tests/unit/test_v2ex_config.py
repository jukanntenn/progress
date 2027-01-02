"""Unit tests for V2exIntegrationConfig validation."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from progress.integrations.v2ex.config import (
    _RETIRED_TABS,
    V2exIntegrationConfig,
    retired_tabs,
    served_tabs,
    tab_display,
    tab_url,
)


class TestDefaults:
    def test_defaults(self) -> None:
        cfg = V2exIntegrationConfig()
        assert cfg.base_url == "https://www.v2ex.com"
        assert cfg.interest_profile == ""
        assert cfg.tabs == ["jobs", "create"]
        assert cfg.max_summaries == 8


class TestTabsValidator:
    def test_rejects_empty_list(self) -> None:
        with pytest.raises(ValidationError):
            V2exIntegrationConfig(tabs=[])

    @pytest.mark.parametrize("tab", ["Jobs", "jobs node", "", "../jobs", "jobs?x=1", "j" * 65, "-jobs"])
    def test_rejects_malformed_node_name(self, tab: str) -> None:
        with pytest.raises(ValidationError):
            V2exIntegrationConfig(tabs=[tab])

    def test_accepts_list_tabs_and_any_node_name(self) -> None:
        cfg = V2exIntegrationConfig(tabs=["hot", "all", "jobs", "create", "programmer", "python", "node_1", "node-2"])
        assert cfg.tabs == ["hot", "all", "jobs", "create", "programmer", "python", "node_1", "node-2"]

    def test_keeps_retired_tabs_so_the_rest_of_the_config_survives(self) -> None:
        cfg = V2exIntegrationConfig(tabs=["jobs", "creative"])
        assert cfg.tabs == ["jobs", "creative"]
        assert served_tabs(cfg.tabs) == ["jobs"]
        assert retired_tabs(cfg.tabs) == ["creative"]

    def test_dedupes_preserving_order(self) -> None:
        cfg = V2exIntegrationConfig(tabs=["jobs", "create", "jobs", "tech"])
        assert cfg.tabs == ["jobs", "create", "tech"]


class TestSourceHelpers:
    def test_served_and_retired_partition_the_tabs(self) -> None:
        assert {"creative", "city", "r2"} == _RETIRED_TABS
        tabs = ["jobs", "creative", "city", "r2"]
        assert served_tabs(tabs) == ["jobs"]
        assert retired_tabs(tabs) == ["creative", "city", "r2"]
        assert served_tabs([]) == retired_tabs([]) == []

    def test_tab_url_points_a_list_at_the_tab_and_a_node_at_go(self) -> None:
        assert tab_url("https://www.v2ex.com", "hot") == "https://www.v2ex.com/?tab=hot"
        assert tab_url("https://www.v2ex.com", "all") == "https://www.v2ex.com/?tab=all"
        assert tab_url("https://www.v2ex.com", "jobs") == "https://www.v2ex.com/go/jobs"
        assert tab_url("http://h:1", "programmer") == "http://h:1/go/programmer"


class TestMaxSummariesBounds:
    def test_rejects_zero(self) -> None:
        with pytest.raises(ValidationError):
            V2exIntegrationConfig(max_summaries=0)

    def test_rejects_above_twenty(self) -> None:
        with pytest.raises(ValidationError):
            V2exIntegrationConfig(max_summaries=21)

    def test_accepts_bounds(self) -> None:
        assert V2exIntegrationConfig(max_summaries=1).max_summaries == 1
        assert V2exIntegrationConfig(max_summaries=20).max_summaries == 20


class TestExtraForbid:
    def test_rejects_unknown_field(self) -> None:
        with pytest.raises(ValidationError):
            V2exIntegrationConfig(unknown_field="x")  # type: ignore[call-arg]  # ty:ignore[unknown-argument]


class TestSchema:
    def test_ui_metadata(self) -> None:
        schema = V2exIntegrationConfig.model_json_schema()
        assert schema["ui_group"] == "integrations"
        assert schema["ui_order"] == 130

    def test_interest_profile_marked_textarea(self) -> None:
        schema = V2exIntegrationConfig.model_json_schema()
        assert schema["properties"]["interest_profile"]["format"] == "textarea"

    def test_tabs_description_names_the_sources(self) -> None:
        description = V2exIntegrationConfig.model_json_schema()["properties"]["tabs"]["description"]
        assert "`hot`" in description and "`all`" in description and "node name" in description


class TestTabDisplay:
    def test_known_tab(self) -> None:
        assert tab_display("jobs") == ("酷工作", "🎯")
        assert tab_display("create") == ("分享创造", "💡")
        assert tab_display("hot") == ("热门", "🔥")

    def test_unknown_node_falls_back_to_its_id(self) -> None:
        assert tab_display("programmer") == ("programmer", "📋")
