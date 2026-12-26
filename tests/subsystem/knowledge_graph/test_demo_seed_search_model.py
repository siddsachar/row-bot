"""The docs capture's demo profile uses a search model already on the computer, never a download."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.docs import seed_real_app_demo_data as seeder

pytestmark = pytest.mark.subsystem


def _model_files(cache: Path, repo_id: str) -> None:
    snapshot = cache / ("models--" + repo_id.replace("/", "--")) / "snapshots" / "abc123"
    (snapshot / "1_Pooling").mkdir(parents=True)
    for name in ("config.json", "model.safetensors", "tokenizer.json", "1_Pooling/config.json"):
        (snapshot / name).write_text("{}", encoding="utf-8")
    (snapshot / "modules.json").write_text(
        json.dumps([{"path": "1_Pooling", "type": "sentence_transformers.models.Pooling"}]), encoding="utf-8"
    )


@pytest.fixture
def demo_profile(tmp_path: Path, monkeypatch, reload_for_data_dir):
    # The seed points Hugging Face at the cache for the rest of its run: put both back afterwards.
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "unused"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    (config,) = reload_for_data_dir(tmp_path / "data", "row_bot.embedding_config")
    return config


def test_a_cached_model_other_than_the_default_becomes_the_profiles_search_model(
    tmp_path: Path, demo_profile
) -> None:
    cache = tmp_path / "hf"
    _model_files(cache, demo_profile.LOCAL_MODELS["nomic-v1.5"]["model"])

    assert seeder._seed_search_model(cache) == "nomic-v1.5"
    assert demo_profile.get_embedding_config()["local_model"] == "nomic-v1.5"


def test_the_default_model_in_the_cache_leaves_the_profile_on_its_default(tmp_path: Path, demo_profile) -> None:
    cache = tmp_path / "hf"
    default = demo_profile.DEFAULT_CONFIG["local_model"]
    _model_files(cache, demo_profile.LOCAL_MODELS[default]["model"])
    _model_files(cache, demo_profile.LOCAL_MODELS["nomic-v1.5"]["model"])

    assert seeder._seed_search_model(cache) == default
    assert not demo_profile.CONFIG_PATH.exists()


def test_a_cache_without_a_whole_model_stops_the_seed(tmp_path: Path, demo_profile) -> None:
    cache = tmp_path / "hf"
    (cache / "models--nomic-ai--nomic-embed-text-v1.5" / "snapshots" / "abc123").mkdir(parents=True)

    with pytest.raises(SystemExit, match="No local search model"):
        seeder._seed_search_model(cache)
    assert not demo_profile.CONFIG_PATH.exists()
