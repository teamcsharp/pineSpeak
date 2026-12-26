"""Small dependency-free client for other Spark applications. No transcript execution."""
import json
import urllib.request
from pathlib import Path

class PineSpeakClient:
    def __init__(self,token_file,base_url="http://127.0.0.1:8179"):
        self.token=Path(token_file).read_text().strip()
        self.base_url=base_url.rstrip("/")+"/api/v1/pinespeak"

    def request(self,path,method="GET",body=None):
        req=urllib.request.Request(self.base_url+path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"},method=method)
        with urllib.request.urlopen(req,timeout=220) as response:
            return json.load(response)

    def latest(self):
        return self.request("/entries/latest")

    def events(self,after=0):
        """Persist next_cursor after handling each batch; delivery may be repeated."""
        return self.request("/events?after="+str(int(after)))

    def transcribe(self,recording_id):
        return self.request("/jobs/transcribe","POST",{"recording_id":recording_id})
