import pytest

from gsc_ai_ingest import config
from gsc_ai_ingest.auth import ScopeError, check_scopes
from gsc_ai_ingest.constants import SCOPE_BIGQUERY, SCOPE_WEBMASTERS_RO, SCOPE_WEBMASTERS_RW


def test_repo_config_refuses_placeholders():
    with pytest.raises(config.ConfigError, match="placeholder"):
        config.load("config.toml" if __import__("os").path.exists("config.toml") else "../config.toml")


def test_target_dataset_fixed():
    with pytest.raises(config.ConfigError):
        config.parse({"gcp": {"project": "p", "location": "US", "target_dataset": "other"},
                      "properties": [{"site_url": "sc-domain:x.com"}]})


def test_bad_identifier():
    with pytest.raises(config.ConfigError):
        config.parse({"gcp": {"project": "p`; DROP", "location": "US"}, "properties": [{"site_url": "sc-domain:x.com"}]})


def test_property_domain():
    c = config.parse({"gcp": {"project": "p", "location": "US"},
                      "properties": [{"site_url": "https://www.genetec.com/"}]})
    assert c.properties[0].domain == "www.genetec.com"


def test_scope_check():  # SP-2 (functional)
    check_scopes([SCOPE_WEBMASTERS_RO, SCOPE_BIGQUERY])
    with pytest.raises(ScopeError):
        check_scopes([SCOPE_WEBMASTERS_RW, SCOPE_WEBMASTERS_RO])
    with pytest.raises(ScopeError):
        check_scopes([SCOPE_BIGQUERY])
