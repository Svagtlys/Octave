"""derive_model_tags: the documented heuristic map, row by row (spec #189 §2).

Pure function — ModelInfo in, tags out. Case-insensitive keys/values;
unrecognized or wrong-typed values are ignored, never raised on.
"""

from octave.db.model_tags import DERIVED_TAG_NAMES, derive_model_tags


def _model_info(id: str = "m", extra: dict | None = None, **kw) -> dict:
    """pi-catalog entry shim (Phase 5): the derivation now consumes plain
    pi ModelInfo dicts; tests build them the old dataclass way."""
    entry = {"id": id, **(extra or {})}
    entry.update(kw)
    return entry




def _model(extra: dict) -> dict:
    return _model_info(id="m", extra=extra)


def test_vocabulary_is_the_canonical_six() -> None:
    assert DERIVED_TAG_NAMES == frozenset(
        {"vision", "tools", "thinking", "embedding", "image_gen", "audio"}
    )


# -- vision -------------------------------------------------------------------


def test_vision_from_ollama_modality() -> None:
    tags = derive_model_tags(_model({"architecture": {"modality": "image"}}))
    assert tags == frozenset({"vision"})


def test_vision_from_input_modalities() -> None:
    tags = derive_model_tags(
        _model({"architecture": {"input_modalities": ["image", "text"]}})
    )
    assert tags == frozenset({"vision"})


def test_vision_from_supported_content_types() -> None:
    tags = derive_model_tags(_model({"supported_content_types": ["image", "text"]}))
    assert tags == frozenset({"vision"})


# -- audio --------------------------------------------------------------------


def test_audio_from_input_modalities() -> None:
    tags = derive_model_tags(_model({"architecture": {"input_modalities": ["audio"]}}))
    assert tags == frozenset({"audio"})


def test_audio_from_modality_string() -> None:
    tags = derive_model_tags(_model({"architecture": {"modality": "audio"}}))
    assert tags == frozenset({"audio"})


# -- image_gen ------------------------------------------------------------------


def test_image_gen_from_output_modalities() -> None:
    tags = derive_model_tags(
        _model({"architecture": {"output_modalities": ["image"]}})
    )
    assert tags == frozenset({"image_gen"})


def test_image_gen_from_capabilities() -> None:
    tags = derive_model_tags(_model({"capabilities": ["image_generation"]}))
    assert tags == frozenset({"image_gen"})


# -- tools -----------------------------------------------------------------------


def test_tools_from_capabilities_list() -> None:
    tags = derive_model_tags(_model({"capabilities": ["tool_calling"]}))
    assert tags == frozenset({"tools"})


def test_tools_from_boolean_flag() -> None:
    tags = derive_model_tags(_model({"supports_tools": True}))
    assert tags == frozenset({"tools"})


def test_tools_boolean_false_adds_nothing() -> None:
    tags = derive_model_tags(_model({"supports_tools": False}))
    assert tags == frozenset()


# -- thinking ---------------------------------------------------------------------


def test_thinking_from_capabilities_list() -> None:
    tags = derive_model_tags(_model({"capabilities": ["reasoning"]}))
    assert tags == frozenset({"thinking"})


def test_thinking_from_boolean_flag() -> None:
    tags = derive_model_tags(_model({"supports_thinking": True}))
    assert tags == frozenset({"thinking"})


# -- embedding ---------------------------------------------------------------------


def test_embedding_from_capabilities_list() -> None:
    tags = derive_model_tags(_model({"capabilities": ["embedding"]}))
    assert tags == frozenset({"embedding"})


def test_embedding_from_model_type() -> None:
    tags = derive_model_tags(_model({"model_type": "embedding"}))
    assert tags == frozenset({"embedding"})


# -- combined / tolerant -------------------------------------------------------------


def test_multiple_capabilities_combine() -> None:
    tags = derive_model_tags(
        _model(
            {
                "architecture": {"input_modalities": ["image", "text"]},
                "supports_tools": True,
                "capabilities": ["thinking"],
            }
        )
    )
    assert tags == frozenset({"vision", "tools", "thinking"})


def test_case_insensitive_keys_and_values() -> None:
    tags = derive_model_tags(
        _model({"architecture": {"modality": "IMAGE"}, "Capabilities": ["Tools"]})
    )
    assert tags == frozenset({"vision", "tools"})


def test_capabilities_as_dict_reads_keys() -> None:
    tags = derive_model_tags(_model({"capabilities": {"vision": True, "tools": True}}))
    assert tags == frozenset({"vision", "tools"})


def test_unrecognized_metadata_is_ignored() -> None:
    tags = derive_model_tags(
        _model({"foo": "bar", "capabilities": ["magic"], "object": "model"})
    )
    assert tags == frozenset()


def test_wrong_typed_values_are_ignored_not_raised() -> None:
    tags = derive_model_tags(
        _model(
            {
                "architecture": "not-a-dict",
                "capabilities": 42,
                "supported_content_types": "image",  # str, not list
            }
        )
    )
    assert tags == frozenset()


def test_empty_extra_derives_nothing() -> None:
    assert derive_model_tags(_model_info(id="m")) == frozenset()


# -- labels (Lemonade dialect, issue #189 follow-up) ----------------------------


def test_labels_tool_calling_maps_to_tools() -> None:
    tags = derive_model_tags(_model({"labels": ["chat", "custom", "tool-calling"]}))
    assert tags == frozenset({"tools"})


def test_labels_embeddings_maps_to_embedding() -> None:
    tags = derive_model_tags(_model({"labels": ["custom", "embeddings"]}))
    assert tags == frozenset({"embedding"})


def test_labels_audio_generation_maps_to_audio() -> None:
    tags = derive_model_tags(_model({"labels": ["audio-generation"]}))
    assert tags == frozenset({"audio"})


def test_labels_tts_maps_to_audio() -> None:
    tags = derive_model_tags(_model({"labels": ["tts"]}))
    assert tags == frozenset({"audio"})


def test_labels_transcription_maps_to_audio() -> None:
    tags = derive_model_tags(
        _model({"labels": ["transcription", "realtime-transcription"]})
    )
    assert tags == frozenset({"audio"})


def test_labels_image_and_edit_map_to_image_gen() -> None:
    assert derive_model_tags(_model({"labels": ["image", "edit"]})) == frozenset(
        {"image_gen"}
    )


def test_labels_vision_maps_to_vision() -> None:
    tags = derive_model_tags(_model({"labels": ["chat", "vision", "tool-calling"]}))
    assert tags == frozenset({"vision", "tools"})


def test_labels_image_alone_does_not_derive_vision() -> None:
    """Lemonade's ``image`` label marks image-producing models, not visual
    input — it must not imply ``vision``."""
    assert derive_model_tags(_model({"labels": ["image"]})) == frozenset({"image_gen"})


def test_labels_unrecognized_vocabulary_is_ignored() -> None:
    tags = derive_model_tags(
        _model({"labels": ["chat", "custom", "roleplay", "storytelling", "mtp", "hot"]})
    )
    assert tags == frozenset()


def test_labels_combine_with_other_sources() -> None:
    tags = derive_model_tags(
        _model(
            {
                "labels": ["chat", "vision", "tool-calling"],
                "supports_thinking": True,
            }
        )
    )
    assert tags == frozenset({"vision", "tools", "thinking"})
