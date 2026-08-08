#!/usr/bin/env python3
"""
Deep Disk Cleaner - 深度磁盘清理工具
======================================
A professional disk cleaning and analysis tool with modern GUI.

Features:
  - Disk scanning and analysis
  - Junk file detection and cleaning
  - Large file finder
  - Duplicate file detection
  - Disk usage visualization (treemap)
  - System information dashboard

Usage:
  python main.py              # Start with default settings
  python main.py --port 8080  # Start on custom port
  python main.py --host 0.0.0.0  # Listen on all interfaces
"""

import os
import sys
import argparse
import webbrowser
import threading
import time


def main():
    """Main entry point for Deep Disk Cleaner."""
    parser = argparse.ArgumentParser(
        description="Deep Disk Cleaner - Professional disk cleaning and analysis tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                  Start the application
  python main.py --port 8080      Use port 8080
  python main.py --no-browser     Don't auto-open browser
        """
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind to (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Don't open browser automatically")
    parser.add_argument("--debug", action="store_true", help="Enable debug mode")

    args = parser.parse_args()

    # Check if static directory exists
    static_dir = os.path.join(os.path.dirname(__file__), "static")
    if not os.path.exists(static_dir):
        print(f"Error: Static directory not found at {static_dir}")
        print("Please ensure the 'static' directory is present.")
        sys.exit(1)

    # Check if index.html exists
    index_path = os.path.join(static_dir, "index.html")
    if not os.path.exists(index_path):
        print(f"Error: Frontend file not found at {index_path}")
        sys.exit(1)

    # Print banner
    print("""
    ╔═══════════════════════════════════════════════╗
    ║         Deep Disk Cleaner  v1.0               ║
    ║         深度磁盘清理工具                        ║
    ║                                                ║
    ║   Features:                                    ║
    ║   ✓ Disk scanning & analysis                   ║
    ║   ✓ Junk file detection                        ║
    ║   ✓ Large file finder                          ║
    ║   ✓ Duplicate file detection                   ║
    ║   ✓ Disk usage visualization                   ║
    ║   ✓ Real-time progress                         ║
    ╚═══════════════════════════════════════════════╝
    """)

    # Start the server
    from server import run_server

    # Auto-open browser
    if not args.no_browser:
        url = f"http://{args.host}:{args.port}"
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    # Run server
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
