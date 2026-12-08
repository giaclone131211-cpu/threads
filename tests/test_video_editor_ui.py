from html.parser import HTMLParser
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "css" / "style.css").read_text(encoding="utf-8")
APP = (ROOT / "app.py").read_text(encoding="utf-8")


class ElementCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.elements = []
        self._hidden_stack = []
        self.placements = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get("id")
        hidden = "hidden" in attrs or any(self._hidden_stack)
        if element_id:
            self.ids.append(element_id)
            self.placements[element_id] = hidden
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self._hidden_stack.append("hidden" in attrs)

    def handle_endtag(self, tag):
        if self._hidden_stack:
            self._hidden_stack.pop()


def test_ui_ids_are_unique_and_required_video_controls_exist():
    parser = ElementCollector()
    parser.feed(HTML)
    duplicates = sorted({item for item in parser.ids if parser.ids.count(item) > 1})
    assert not duplicates, f"Duplicate IDs: {duplicates}"
    for element_id in [
        "tts-init", "tts-voice", "karaoke-title", "karaoke-bg", "karaoke-bg-name",
        "video-card-scale", "video-card-x", "video-card-y", "video-card-radius",
        "video-caption-size", "video-caption-y", "video-caption-opacity",
        "video-show-scene-label", "segments-export", "segments-download",
        "segments-preview-video", "segments-preview-status", "abbrev-sample-text",
        "editor-preview-canvas", "editor-load-preview", "editor-play", "editor-stop",
        "editor-timeline-scrub", "editor-video-track", "editor-audio-track",
        "editor-timeline-zoom", "editor-timeline-fit",
    ]:
        assert element_id in parser.ids


def test_voice_studio_exposes_only_engine_and_voice_selection():
    assert 'id="tts-init"' in HTML
    assert 'id="tts-voice"' in HTML
    assert 'class="tts-text-control" hidden' in HTML
    assert 'id="abbrev-settings"' in HTML
    assert 'id="abbrev-settings" open' not in HTML
    assert 'id="abbrev-sample-text"' in HTML
    assert 'class="tts-actions" hidden' in HTML
    assert 'id="karaoke-studio" aria-labelledby="karaoke-heading" hidden' in HTML
    assert 'id="listen-result" hidden' in HTML


def test_background_video_picker_is_in_visible_scene_editor():
    editor = HTML.index('class="video-editor-panel"')
    picker = HTML.index('id="karaoke-bg"')
    advanced = HTML.index('id="video-advanced-settings"')
    assert editor < picker < advanced
    assert 'accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov"' in HTML
    parser = ElementCollector()
    parser.feed(HTML)
    assert parser.placements["karaoke-file-scenes"] is True
    assert HTML.index('id="karaoke-bg"') < HTML.index('id="karaoke-studio" aria-labelledby="karaoke-heading" hidden')


def test_scene_editor_keeps_tts_core_and_hidden_file_pair_core():
    assert "async function submitSegmentSpeech(segment)" in JS
    assert "async function completeSegmentSpeech(segment)" in JS
    assert "async function exportKaraokeFromFiles()" in JS
    assert 'id="karaoke-file-scenes"' in HTML
    assert "const exportSegments = narrationSegments.slice()" in JS
    assert "getIncompleteNarrationSegments" in JS


def test_preview_then_download_flow_is_separate():
    assert 'id="segments-preview-video" class="segments-preview-video" controls' in HTML
    assert 'id="segments-download" disabled' in HTML
    assert "segmentedPreviewBlob = blob" in JS
    assert "previewVideo.src = segmentedPreviewUrl" in JS
    assert "function downloadSegmentedPreview()" in JS
    download_fn = JS.split("function downloadSegmentedPreview()", 1)[1].split("async function exportVideo()", 1)[0]
    assert "if (!segmentedPreviewBlob || !segmentedPreviewUrl)" in download_fn
    assert "convertWebMToMp4(segmentedPreviewBlob" in download_fn
    assert "downloadBlob(mp4" in download_fn


def test_abbreviation_normalization_is_exposed_and_preview_uses_sample_text():
    assert 'id="abbrev-settings"' in HTML
    assert 'id="abbrev-settings" open' not in HTML
    assert 'id="abbrev-rules"' in HTML
    assert "'/api/tts/abbreviations'" in JS or '"/api/tts/abbreviations"' in JS
    assert "document.getElementById('abbrev-sample-text').value.trim()" in JS
    assert "viet_tat.normalize_for_speech" in (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'Mình ko biết mn đã đọc tin nhắn chưa, bạn cứ ib hoặc rep nhé.' in HTML


def test_live_preview_has_monitor_transport_and_timeline():
    for element_id in ["editor-preview-canvas", "editor-load-preview", "editor-play",
                       "editor-stop", "editor-timeline-scrub", "editor-video-track", "editor-audio-track"]:
        assert f'id="{element_id}"' in HTML
    for function_name in ["loadLiveEditorPreview", "playLiveEditorPreview", "renderLiveEditorFrame",
                          "renderLiveTimelineTracks", "seekLiveEditor", "reorderLiveEditorScene",
                          "drawEditorWaveform"]:
        assert f"function {function_name}" in JS or f"async function {function_name}" in JS
    assert "drawSegmentKaraokeFrame(" in JS
    assert "editor-preview-canvas" in JS
    assert "renderLiveEditorFrame();" in JS
    assert ".editor-timeline-clip.is-current" in CSS
    assert "draggable = true" in JS
    assert "--editor-playhead" in CSS
    assert ".editor-waveform" in CSS
    assert "editorCanvas.addEventListener('pointerdown'" in JS
    assert "editorCanvas.addEventListener('wheel'" in JS
    assert "editorCanvas.addEventListener('dblclick'" in JS


def test_abbreviation_defaults_cover_common_social_shortcuts():
    from core.viet_tat import normalize_for_speech
    normalized, _ = normalize_for_speech("ko biết mn, cứ ib hoặc rep nhé")
    assert normalized == "không biết mọi người, cứ nhắn tin riêng hoặc trả lời nhé"


def test_advanced_editor_controls_affect_canvas_rendering():
    for key in ["cardScale", "cardX", "cardY", "cardRadius", "captionSize", "captionY", "captionOpacity", "showSceneLabel"]:
        assert key in JS
    assert "readVideoEditorOptions()" in JS
    assert "editorOptions.cardScale" in JS
    assert "editorOptions.captionSize" in JS
    assert "editorOptions.captionOpacity" in JS
    assert "@media (max-width:760px)" in CSS
    assert ".segments-preview-video" in CSS


def test_video_frame_has_no_narration_placeholder_progress_or_card_border():
    renderer = JS.split("function drawSegmentKaraokeFrame(", 1)[1].split("function refreshKaraokeFileControls(", 1)[0]
    assert "ĐANG PHÁT THUYẾT MINH" not in renderer
    assert "1815" not in renderer
    assert "cardScale" in renderer
    assert "ctx.drawImage(image, x, y, drawW, drawH)" in renderer
    assert "x - 5" not in renderer
    assert "shadowBlur = 26" not in renderer
    assert "Không ghi tiến độ" not in renderer


def test_post_and_comment_attachments_are_grouped_into_one_scene_with_sequential_media():
    assert "media_urls" in JS
    assert "segment.mediaUrls" in JS
    assert "loadEditorImage(url" in JS
    assert "groupedMediaIndex(entry, mediaImages.length, time)" in JS
    assert "estimateGroupedSceneDuration(buffer.duration, segments[index], mediaCount)" in JS
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "const timeline = prepared.timeline" in export
    assert "displayDuration" in JS
    assert "Một bài/bình luận là một cụm duy nhất" in JS
    assert "mediaImages" in JS


def test_group_duration_uses_manual_image_time_and_preserves_audio_length():
    helper = JS.split("function estimateGroupedSceneDuration(", 1)[1].split("function groupedMediaIndex(", 1)[0]
    assert "mediaDurationList(segment" in helper
    assert "Math.max(audioDuration, durations.reduce((sum, value) => sum + value, 0))" in helper
    timing = JS.split("function groupedMediaIndex(", 1)[1].split("function drawLiveEditorPlaceholder", 1)[0]
    assert "entry.imageDuration" in timing
    assert "entry.mediaDurations?.[index]" in timing
    assert "return mediaCount - 1" in timing
    assert "cursor = entry.end + (index < buffers.length - 1 ? 0.12 : 0)" in JS


def test_per_image_timing_updates_live_timeline_and_cache_key():
    signature = JS.split("function editorPreviewSignature(", 1)[1].split("function loadEditorImage(", 1)[0]
    assert "selectedImageDuration()" in signature
    assert "mediaDurationList(segment, mediaCount)" in signature
    assert "durations}`" in signature

    rebuild = JS.split("function rebuildLiveTimelineFromImageDurations(", 1)[1].split("function renderImageTimingControls(", 1)[0]
    assert "liveEditorPreview.audioBuffers.map" in rebuild
    assert "estimateGroupedSceneDuration(buffer.duration, segment, mediaCount)" in rebuild
    assert "liveEditorPreview.totalDuration = cursor" in rebuild
    assert "renderLiveTimelineTracks()" in rebuild

    controls = JS.split("function renderImageTimingControls(", 1)[1].split("function drawLiveEditorPlaceholder", 1)[0]
    assert "segment.mediaDurations[imageIndex] = Number(slider.value)" in controls
    assert "rebuildLiveTimelineFromImageDurations()" in controls
    assert "Thời gian ảnh đã được áp dụng ngay" in controls


def test_grouped_scene_waits_for_both_voice_and_image_sequence_before_advancing():
    helper = JS.split("function estimateGroupedSceneDuration(", 1)[1].split("function groupedMediaIndex(", 1)[0]
    assert "Math.max(audioDuration, durations.reduce((sum, value) => sum + value, 0))" in helper
    indexer = JS.split("function groupedMediaIndex(", 1)[1].split("function rebuildLiveTimelineFromImageDurations(", 1)[0]
    assert "return mediaCount - 1" in indexer
    assert "giữ ảnh cuối tới hết WAV" in indexer


def test_segmented_preview_and_export_never_silently_drop_cards_without_wav():
    readiness = JS.split("function getIncompleteNarrationSegments(", 1)[1].split("function describeIncompleteNarrationSegments", 1)[0]
    assert "!segment.jobId" in readiness
    assert "!segment.audioUrl" in readiness
    assert "segment.pending" in readiness
    assert "'stale'" in readiness
    preview = JS.split("async function loadLiveEditorPreview()", 1)[1].split("async function playLiveEditorPreview()", 1)[0]
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "getIncompleteNarrationSegments()" in preview
    assert "const segments = narrationSegments.slice()" in preview
    assert "getIncompleteNarrationSegments()" in export
    assert "const exportSegments = narrationSegments.slice()" in export
    assert "bỏ qua" not in export.lower()


def test_segmented_export_requests_frames_and_aborts_if_tab_is_hidden():
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "createCanvasFrameCapture(canvas, outputFrameRate)" in export
    assert "captureCanvasFrame(canvasCapture)" in export
    assert "renderedFrameCount" in export
    assert "document.addEventListener('visibilitychange', visibilityHandler)" in export
    assert "Đã dừng kết xuất vì tab ThreadsCity bị ẩn" in export
    assert "segmentedPreviewExpectedDuration = previewMeta.duration" in export



def test_webm_preview_metadata_falls_back_to_controlled_timeline_when_duration_is_infinite():
    helper = JS.split("function readVideoBlobMetadata(", 1)[1].split("function readVideoEditorOptions", 1)[0]
    assert "expectedDuration = 0" in helper
    assert "Number.isFinite(value)" in helper
    assert "video.duration" in helper
    assert "seekable.end" in helper
    assert "buffered.end" in helper
    assert "expected : 0" in helper or "expected > 0 ? expected : 0" in helper
    assert "timeline-clock" in helper
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "readVideoBlobMetadata(blob, totalDuration)" in export

def test_mp4_download_checks_preview_metadata_before_saving():
    converter = JS.split("async function convertWebMToMp4(", 1)[1].split("function downloadBlob", 1)[0]
    assert "form.append('fps'" in converter
    assert "X-Video-Frame-Count" in converter
    download = JS.split("async function downloadSegmentedPreview()", 1)[1].split("async function exportVideo()", 1)[0]
    assert "segmentedPreviewExpectedDuration" in download
    assert "readVideoBlobMetadata(mp4, segmentedPreviewExpectedDuration)" in download
    assert "Math.abs(mp4Meta.duration - segmentedPreviewExpectedDuration)" in download


def test_mp4_backend_preserves_common_av_timestamps_and_rejects_sparse_output():
    route = APP.split('@app.post("/api/video/convert-mp4")', 1)[1].split("@app.", 1)[0]
    assert 'video_filter = f"fps={fps}:round=near,format=yuv420p"' in route
    assert 'audio_filter = "aresample=48000:async=0"' in route
    assert '"-copyts", "-start_at_zero"' in route
    assert 'command.extend(["-t", f"{target_duration:.6f}"])' in route
    assert '"-shortest"' not in route
    assert 'setpts=PTS-STARTPTS' not in route
    assert 'asetpts=PTS-STARTPTS' not in route
    assert 'aresample=async=1:first_pts=0' not in route
    assert 'sync_error > sync_tolerance' in route
    assert 'first_stream_pts(source, "a")' in route
    assert 'first_stream_pts(target, "a")' in route
    assert 'frame_count < max(2, int(expected_frames * 0.95))' in route
    assert '"X-Video-Frame-Count"' in route
    assert '"X-Video-Duration"' in route
    assert '"X-Video-AV-Offset-Source"' in route
    assert '"X-Video-AV-Offset-Output"' in route
    assert "MP4_TRUNCATED" in route
    assert "MP4_DURATION_MISMATCH" in route


def test_segmented_preview_starts_recording_and_audio_from_same_clock():
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "recorder.start(1000);" in export
    assert "const startAt = audioContext.currentTime" in export
    assert "recordingStartTimer" not in export
    assert "recordingStarted" not in export
    assert "audioContext.state !== 'running'" in export
    assert "audioContext.currentTime + 0.35" not in export
    assert "segmentedPreviewExpectedDuration = previewMeta.duration" in export
    assert "readVideoBlobMetadata(blob, totalDuration)" in export


def test_mp4_export_uses_the_measured_preview_duration():
    converter = JS.split("async function convertWebMToMp4(", 1)[1].split("function downloadBlob", 1)[0]
    download = JS.split("async function downloadSegmentedPreview()", 1)[1].split("async function exportVideo()", 1)[0]
    assert "form.append('duration', Number(targetDuration).toFixed(6))" in converter
    assert "segmentedPreviewExpectedDuration);" in download
    assert "X-Video-AV-Offset-Source" in converter
    assert "X-Video-AV-Offset-Output" in converter
    assert "Math.abs(outputAvOffset - sourceAvOffset) > syncTolerance" in converter


def test_h264_export_uses_fast_encoder_preset_without_lowering_crf_quality():
    backend = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"-preset", "veryfast", "-crf", "18"' in backend


def test_segmented_export_never_waits_for_delayed_mediarecorder_start_event():
    export = JS.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "recordingStartTimer" not in export
    assert "recordingStarted" not in export
    assert "setTimeout(() => settleStart" not in export
    assert "recorder.start(1000);" in export
    assert "recorder.state !== 'recording'" in export
    assert "const startAt = audioContext.currentTime" in export
    assert export.index("recorder.start(1000);") < export.index("const startAt = audioContext.currentTime")
    assert "source.start(startAt + timeline[index].start)" in export


def test_karaoke_file_export_uses_same_near_zero_audio_video_start_and_exact_duration():
    export = JS.split("async function exportKaraokeFromFiles()", 1)[1].split("async function exportSegmentedVideo()", 1)[0]
    assert "const startAt = audioContext.currentTime" in export
    assert "const startAt = audioContext.currentTime + 0.35" not in export
    assert export.index("recorder.start(1000);") < export.index("source.start(startAt + timeline[index].start)")
    assert "startAt + totalDuration + 0.25" not in export
    assert "convertWebMToMp4(blob, 'karaoke-tu-chon', outputFrameRate, totalDuration)" in export


def test_multi_image_comment_preview_shows_clickable_thumbnails_for_every_attachment():
    assert 'id="editor-media-thumbnails"' in HTML
    assert "function renderEditorMediaStrip(segmentIndex, time, activeMediaIndex)" in JS
    strip = JS.split("function renderEditorMediaStrip(", 1)[1].split("function renderLiveEditorFrame(", 1)[0]
    assert "images.forEach((image, imageIndex)" in strip
    assert "Ảnh ${imageIndex + 1}/${images.length}" in strip
    assert "seekLiveEditor(Math.max(currentEntry.start, target))" in strip
    frame = JS.split("function renderLiveEditorFrame(", 1)[1].split("function seekLiveEditor(", 1)[0]
    assert "renderEditorMediaStrip(activeIndex, time, mediaIndex)" in frame


def test_multi_image_group_advances_all_images_by_each_configured_duration():
    indexer = JS.split("function groupedMediaIndex(", 1)[1].split("function rebuildLiveTimelineFromImageDurations(", 1)[0]
    assert "cursor += entry.mediaDurations?.[index] || entry.imageDuration || selectedImageDuration()" in indexer
    assert "if (local < cursor) return index" in indexer
    assert "return mediaCount - 1" in indexer
