import threading
import time
import webbrowser

from app import app, init_db


HOST = "127.0.0.1"
PORT = 5000
URL = f"http://{HOST}:{PORT}"


def open_browser():
    time.sleep(2)
    webbrowser.open(URL)


if __name__ == "__main__":
    print("==============================================")
    print(" Consumption Pattern Analysis Web App")
    print("==============================================")
    print()
    print(f"Server URL: {URL}")
    print("A browser window will open automatically.")
    print("Keep this window open while using the app.")
    print("Press Ctrl + C to stop the server.")
    print()

    init_db()
    threading.Thread(target=open_browser, daemon=True).start()
    app.run(host=HOST, port=PORT, debug=False, use_reloader=False)
