"""Start DRAKOS on this computer and open its search page."""
import argparse
import json
import threading
import time
import urllib.request
import webbrowser

import uvicorn


def main():
    parser=argparse.ArgumentParser(description="DRAKOS 미국 기업 리서치")
    parser.add_argument("--port",type=int,default=8799)
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--stop",action="store_true",help="이 포트의 DRAKOS 서버와 백그라운드 수집을 종료합니다.")
    args=parser.parse_args()
    url=f"http://127.0.0.1:{args.port}/"

    def is_ready():
        try:
            with urllib.request.urlopen(url+"api/health",timeout=1) as response:
                return json.loads(response.read(256)).get("app") in {"drakos","folio"}
        except (OSError,ValueError,AttributeError):
            return False

    if args.stop:
        if is_ready():
            request=urllib.request.Request(url+"api/shutdown",method="POST")
            with urllib.request.urlopen(request,timeout=5) as response:
                if not json.load(response).get("stopping"):
                    raise RuntimeError("DRAKOS 종료 요청에 실패했습니다.")
        return
    if is_ready():
        if not args.no_browser:
            webbrowser.open(url)
        print(f"DRAKOS is already running at {url}")
        return
    def open_when_ready():
        for _ in range(120):
            if is_ready():
                webbrowser.open(url)
                return
            time.sleep(.25)
    if not args.no_browser:
        threading.Thread(target=open_when_ready,daemon=True).start()
    from app import app
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=args.port,access_log=False))
    app.state.server=server
    server.run()


if __name__=="__main__":
    main()
