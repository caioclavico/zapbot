"""Download the two pinned archives on an Actions-hosted disposable runner."""
import hashlib
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

PIN = {
    "node":(16373406288,459953756,"0b55ba8243cb87cac31b164e3a0e43518e45a3b2112b6d8ffedbda7d29932fbe"),
    "jvm":(16373244066,262417006,"264ed00e6c0aa642f125512718f44ecb4e25b2035cbab9c25164cd4c15f94ca2"),
}
API="https://api.github.com/repos/caioclavico/zapbot/actions/artifacts/"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def trusted_cdn(url):
    parts=urllib.parse.urlsplit(url)
    return (parts.scheme=="https" and parts.username is None and parts.password is None
            and parts.port in (None,443) and parts.fragment=="" and bool(re.fullmatch(
                r"[a-z0-9.-]{1,100}\.(?:blob\.core\.windows\.net|actions\.githubusercontent\.com)",
                parts.hostname or "")))


def download(opener,token,target,items=PIN):
    for svc,(artifact,size,expected) in items.items():
        source=urllib.request.Request(API+str(artifact)+"/zip",headers={
            "Authorization":"Bearer "+token,"Accept":"application/vnd.github+json",
            "X-GitHub-Api-Version":"2022-11-28","User-Agent":"Odisseu-isolated-health-ci"})
        try:
            with opener.open(source,timeout=15) as response:
                raise ValueError("GitHub did not redirect to its artifact CDN")
        except urllib.error.HTTPError as redirect:
            url=redirect.headers.get("Location","")
            if redirect.code!=302 or not trusted_cdn(url):
                raise ValueError("GitHub artifact route was not recognized") from None
            redirect.close()
        check=hashlib.sha256()
        count=0
        # Never attach the GitHub token to the CDN request.
        with opener.open(urllib.request.Request(url),timeout=70) as stream, (target/(svc+".zip")).open("xb") as out:
            while chunk:=stream.read(1024*1024):
                count+=len(chunk)
                if count>size:
                    raise ValueError("download exceeds GitHub's pinned size")
                check.update(chunk)
                out.write(chunk)
            if count!=size or check.hexdigest()!=expected:
                raise ValueError("pinned archive verification failed")


def main():
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted"
            or os.environ.get("GITHUB_REPOSITORY")!="caioclavico/zapbot"):
        raise SystemExit("Only the isolated repository CI runner may fetch these images.")
    root=Path(os.environ["RUNNER_TEMP"])
    if not root.is_absolute() or root.resolve(strict=True)!=root:
        raise ValueError("invalid temporary directory")
    target=root/"a6-link-health-input"
    target.mkdir(mode=0o700)
    token=os.environ["GH_TOKEN"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{10,512}",token):
        raise ValueError("invalid GitHub token")
    download(urllib.request.build_opener(NoRedirect(),urllib.request.ProxyHandler({})),token,target)


if __name__=="__main__":main()
