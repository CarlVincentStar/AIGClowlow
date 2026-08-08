from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_frontend_dev_server_uses_same_loopback_host_as_start_script_probe():
    start_script = (ROOT / "start.sh").read_text()
    vite_config = (ROOT / "frontend" / "vite.config.ts").read_text()

    assert 'host: "127.0.0.1"' in vite_config
    assert '==> 启动前端 http://127.0.0.1:5173' in start_script
    assert 'open_when_ready "http://127.0.0.1:5173" 5173 &' in start_script
