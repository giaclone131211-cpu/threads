from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def launcher_text() -> str:
    return (ROOT / "CAI_DAT_VA_CHAY.bat").read_text(encoding="ascii")


def test_launcher_is_ascii_crlf_and_has_conditional_setup():
    content = (ROOT / "CAI_DAT_VA_CHAY.bat").read_bytes()
    assert all(byte < 128 for byte in content)
    assert all(content[index - 1] == 13 for index, byte in enumerate(content) if byte == 10)
    upper = content.decode("ascii").upper()
    assert "PIP INSTALL" in upper
    assert "PLAYWRIGHT INSTALL CHROMIUM" in upper
    assert "WINGET INSTALL" in upper
    assert ":RUN_APP" in upper
    assert ":INSTALL_DEPENDENCIES" in upper


def test_launcher_reuses_existing_environment_before_setup():
    text = launcher_text()
    assert 'if exist "%LOCAL_PY%" call :try_healthy_python "%LOCAL_PY%"' in text
    assert "if defined PY_EXE goto :run_app" in text
    assert text.index(":run_app") > text.index("call :try_healthy_python")
    assert text.index("call :try_healthy_python") < text.index(":install_dependencies")
    assert '"%PY_EXE%" -u "%ROOT%app.py"' in text


def test_launcher_supports_explicit_existing_environment_path():
    text = launcher_text()
    assert 'PYTHON_ENV_PATH.txt' in text
    assert 'call :try_env_path "%%P"' in text
    assert 'call :try_python "%~1"' in text


def test_launcher_installs_only_after_no_healthy_environment_is_found():
    text = launcher_text()
    assert ":install_python" in text and ":create_venv" in text
    assert "pip install --disable-pip-version-check -r \"%ROOT%requirements.txt\"" in text
    assert '"%PY_EXE%" -m playwright install chromium' in text
    assert 'call :try_healthy_python "%LOCAL_PY%"' in text
    assert text.index('call :try_healthy_python "%LOCAL_PY%"') < text.index(":install_python")


def test_launcher_checks_runtime_dependencies_and_python_version():
    text = launcher_text()
    assert "import sys, flask, bs4, playwright, vieneu, faster_whisper" in text
    assert "sys.version_info >= (3,11)" in text


def test_launcher_installs_optional_local_ocr_after_environment_is_selected():
    text = launcher_text()
    assert ":ensure_ocr" in text
    assert 'requirements-ocr.txt' in text
    assert text.index("call :ensure_ocr") > text.index(":run_app")
