from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_settings_dialog_has_api_key_and_persistent_controls():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    for element_id in (
        "app-settings-open", "app-settings-dialog", "settings-api-key",
        "settings-key-toggle", "settings-key-clear", "settings-test-vieneu",
        "settings-save", "settings-tts-provider", "settings-tts-voice", "settings-tts-prosody",
        "settings-video-fps", "settings-video-quality", "settings-editor-zoom",
    ):
        assert f'id="{element_id}"' in html


def test_settings_api_contract_keeps_credentials_out_of_responses():
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '@app.get("/api/settings")' in app_source
    assert '@app.put("/api/settings")' in app_source
    assert '@app.post("/api/settings/test-vieneu")' in app_source
    assert "_is_local_request(request.remote_addr)" in app_source
    assert "api_key_masked" in app_source
    assert "api_key_configured" in app_source
    assert "_write_local_api_key" in app_source


def test_frontend_saves_and_restores_application_settings():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "loadPersistentApplicationSettings" in js
    assert "persistApplicationSettings" in js
    assert "PUT" in js
    assert "settings-api-key" in js
    assert "settings-test-vieneu" in js
    assert "clear_api_keys" in js
    assert "api_keys" in js


def test_settings_support_multiple_rotating_api_keys_and_abbreviation_file_exchange():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id="abbrev-import-button"' in html and 'id="abbrev-export"' in html
    assert '@app.post("/api/abbreviations/import")' in app_source
    assert '@app.get("/api/abbreviations/export")' in app_source
    assert "def _next_vieneu_key" in app_source
    assert "VIENEU_API_KEYS" in app_source
    assert "video_image_duration" in app_source and "video_image_duration" in js


def test_comment_filter_controls_and_higher_limits_are_wired():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    scraper = (ROOT / "core" / "scraper.py").read_text(encoding="utf-8")
    assert 'id="pick-comment-sort"' in html and 'id="pick-min-likes"' in html
    assert "set(range(3, 51, 3))" in app_source
    assert "min_likes: Math.max(0, Number(document.getElementById('pick-min-likes').value) || 0)" in js
    assert "scrolls: int = 8" in scraper


def test_subtitles_hidden_and_manual_per_image_duration_control_is_available():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id="video-image-duration"' in html
    draw = js.split("function drawSegmentKaraokeFrame(", 1)[1].split("function refreshKaraokeFileControls", 1)[0]
    assert "drawKaraokeCaption(ctx" not in draw
    assert "function mediaDurationList" in js
    assert "Math.max(1, Math.min(20" in js
    assert "editor-image-timing-row" in js


def test_local_voice_cloning_controls_and_routes_are_available():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    for element_id in ("local-voice-name", "local-voice-file", "local-voice-add", "local-voice-list", "local-voice-status"):
        assert f'id="{element_id}"' in html
    assert '@app.post("/api/tts/local-voices")' in app_source
    assert '@app.get("/api/tts/local-voices")' in app_source
    assert '@app.delete("/api/tts/local-voices/<profile_id>")' in app_source
    assert "ref_audio=ref_audio_path" in (ROOT / "core" / "tts.py").read_text(encoding="utf-8")
    assert "addLocalVoiceProfile" in js and "refreshLocalVoiceProfiles" in js
    assert "/api/tts/local-voices" in js


def test_clone_voice_profiles_are_merged_into_shared_voice_selector():
    js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    assert "ttsPresetVoiceCatalog" in js
    assert "localVoiceProfiles.map" in js
    assert "Giọng clone (Local)" in js
    assert "preferredSavedVoice.startsWith('clone:')" in js
    assert "document.getElementById('tts-provider').value = 'local'" in js


def test_abbreviation_dictionary_has_compact_searchable_scrolling_list():
    html = (ROOT / "templates/index.html").read_text(encoding="utf-8")
    css = (ROOT / "static/css/style.css").read_text(encoding="utf-8")
    js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    assert 'id="abbrev-search"' in html
    assert 'id="abbrev-summary-count"' in html
    assert 'id="abbrev-visible-count"' in html
    assert "function filterAbbreviationRules()" in js
    assert ".abbrev-rules { max-height:220px; overflow-y:auto" in css


def test_abbreviation_bulk_enable_and_disable_controls_are_wired():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id="abbrev-enable-all"' in html
    assert 'id="abbrev-disable-all"' in html
    assert "setAllAbbreviationRulesEnabled(true)" in js
    assert "setAllAbbreviationRulesEnabled(false)" in js
    assert "await saveAbbreviationRules()" in js
