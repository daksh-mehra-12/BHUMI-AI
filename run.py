#!/usr/bin/env python3
"""
NOVA AI - Master Application Launcher
Launch the Web Dashboard UI or the Command Line Voice Assistant.
Usage:
    python run.py          # Launches Web UI Dashboard (default)
    python run.py --web    # Launches Web UI Dashboard & opens browser
    python run.py --cli    # Launches Desktop Voice/Text CLI Assistant
"""

import argparse
import sys
import threading
import time
import webbrowser
import uvicorn


def launch_web(host="127.0.0.1", port=8000, auto_open=True):
    url = f"http://{host}:{port}"
    print("\n" + "=" * 65)
    print("BHUMI AI - 3D Emotionally Intelligent Agentic Assistant")
    print(f"Web UI Dashboard: {url}")
    print(f"Interactive API Docs: {url}/docs")
    print("Wake Word: Say 'Bhumi' to activate hands-free!")
    print("=" * 65 + "\n")

    if auto_open:
        def _open():
            time.sleep(1.2)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    from server import app
    uvicorn.run(app, host=host, port=port, log_level="info")


def launch_cli():
    print("\n" + "=" * 65)
    print("🎙️ BHUMI AI - Desktop Voice & CLI Mode (Say 'Bhumi')")
    print("=" * 65 + "\n")
    import assistant
    assistant.wishMe()
    running = True
    while running:
        query = assistant.takeCommand()
        if query:
            res = assistant.handle_query(query, speak_output=True)
            if res.get("exit"):
                break


def main():
    parser = argparse.ArgumentParser(description="NOVA AI Launcher")
    parser.add_argument("--cli", action="store_true", help="Launch in Voice/CLI mode")
    parser.add_argument("--web", action="store_true", help="Launch in Web UI mode (default)")
    parser.add_argument("--companion", action="store_true", help="Launch Desktop Anime Companion floating overlay + backend")
    parser.add_argument("--port", type=int, default=8000, help="Port for web server (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open browser")

    args = parser.parse_args()

    if args.cli:
        launch_cli()
    elif args.companion:
        import desktop_companion
        shell = desktop_companion.DesktopCompanionShell(port=args.port, launch_server=True)
        sys.exit(shell.run())
    else:
        launch_web(port=args.port, auto_open=not args.no_browser)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[NOVA AI] Shutting down gracefully. Goodbye!")
        sys.exit(0)
