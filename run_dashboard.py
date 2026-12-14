"""Launch the verified local JSW PR-to-PO Control Tower build.

If an older dashboard is still listening on port 8000, this launcher selects
another free port and verifies the build ID before opening the browser.
"""
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

# Local testing should always start the Ariba import worker unless explicitly
# disabled by the operator in .env. This matches the application startup hook.
os.environ.setdefault("JSW_RUN_IMPORT_WORKER", "1")

import uvicorn

BASE_DIR = Path(__file__).resolve().parent
BUILD_ID = "JSW-PRPO-SECURE-SESSION-5M-30M-SINGLE-LOGIN-12DEC2026"
HOST = "0.0.0.0"
PREFERRED_PORTS = (8000, 8001, 8010, 8011, 8020, 8080)


def port_is_free(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((HOST, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def choose_port():
    for port in PREFERRED_PORTS:
        if port_is_free(port):
            if port != PREFERRED_PORTS[0]:
                print(f"NOTE: Port 8000 is already occupied. Starting this updated build on port {port} instead.")
            return port
    raise RuntimeError("No free dashboard port found (checked 8000, 8001, 8010, 8011, 8020, 8080). Close an older dashboard instance and retry.")


def open_verified_browser(url, expected_build):
    for _ in range(120):
        try:
            with urllib.request.urlopen(url + "/api/build-info", timeout=2) as response:
                info = json.loads(response.read().decode("utf-8"))
            if info.get("build_id") == expected_build:
                webbrowser.open(url + "/login?build=" + expected_build)
                return
        except Exception:
            pass
        time.sleep(0.5)
    print("WARNING: Server started, but the build verification endpoint did not respond. Open the printed URL manually.")


if __name__ == "__main__":
    os.chdir(BASE_DIR)
    port = choose_port()
    local_url = f"http://127.0.0.1:{port}"
    print("\n" + "=" * 72)
    print(" JSW STEEL | PR-to-PO CONTROL TOWER")
    print("=" * 72)
    print(f" Build ID        : {BUILD_ID}")
    try:
        import python_calamine  # noqa: F401
        print(" Excel reader     : Rust Calamine (fast)")
    except ImportError:
        print(" Excel reader     : openpyxl fallback (install requirements for faster imports)")
    print(f" Program folder  : {BASE_DIR}")
    print(f" Local URL       : {local_url}")
    print(f" Login page      : {local_url}/login")
    print(f" Data folder     : {BASE_DIR / 'PO_Database'} (or JSW_DATA_DIR if configured)")
    print(f" Ariba source     : {os.getenv('JSW_ARIBA_SOURCE_DIR', str(BASE_DIR / 'PO_Database'))}")
    print(f" Import worker    : {'enabled' if os.getenv('JSW_RUN_IMPORT_WORKER', '1').lower() in ('1', 'true', 'yes', 'on') else 'DISABLED'}")
    print(f" Auto scan        : every {os.getenv('JSW_AUTO_SCAN_INTERVAL_SECONDS', '120')} seconds")
    print(f" LDAP login       : {'enabled' if os.getenv('JSW_LDAP_ENABLED', '1').lower() in ('1', 'true', 'yes', 'on') else 'DISABLED — set JSW_LDAP_ENABLED=1 in .env'}")
    print(" Excel reports are scanned on startup and then on the configured interval.")
    print(" Keep this terminal open while using the dashboard.")
    print(" Press Ctrl+C to stop the server.\n")
    threading.Thread(target=open_verified_browser, args=(local_url, BUILD_ID), daemon=True).start()
    uvicorn.run("app.main:app", host=HOST, port=port, reload=False, access_log=True)
