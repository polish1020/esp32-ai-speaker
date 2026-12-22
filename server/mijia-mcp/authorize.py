import json, logging, os, sys, time, tempfile
from pathlib import Path
from urllib.parse import urlsplit
from mijiaAPI import mijiaAPI
import qrcode
logging.disable(100)
os.umask(0o077)
root=Path('/var/lib/mijia-mcp')
native=root/'native.json'
status=root/'pair.status'
def mark(text):
    tmp=root/'pair.tmp'
    tmp.write_text(text)
    tmp.replace(status)
step='init'
try:
    if native.exists(): raise RuntimeError()
    with tempfile.TemporaryDirectory(dir=root) as folder:
        path=Path(folder)/'auth.json'
        api=mijiaAPI(path)
        step='login_url'
        data=api._get_qr_login_data()
        for k in ('loginUrl','qr','lp'):
            uri=urlsplit(data[k])
            if uri.scheme!='https' or not (uri.hostname=='account.xiaomi.com' or uri.hostname.endswith('.account.xiaomi.com')):
                mark('unexpected origin '+k+' '+str(uri.hostname));sys.exit(1)
        qrcode.make(data['loginUrl'],box_size=8).save(root/'pair.png')
        (root/'pair.url').write_text(data['qr'])
        mark('waiting')
        step='scan'
        api._complete_qr_login(data)
        mark('verifying')
        step='account'
        old=json.loads((root/'auth.json').read_text())
        check=mijiaAPI(path)
        if str(old['userId'])!=str(check.auth_data['userId']): raise ValueError('account')
        if not check.auth_data.get('passToken'): raise ValueError('missing')
        step='verification'
        if not check.available: raise ValueError('auth')
        homes=check.get_homes_list()
        ds=check.get_devices_list()+check.get_shared_devices_list()
        if not homes or not ds: raise ValueError('devices')
        if native.exists():raise FileExistsError()
        path.chmod(0o600)
        os.replace(path,native)
        mark('success same_user=1 renewable=1 homes='+str(len(homes))+' devices='+str(len(ds)))
except Exception as e:
    mark('failed '+step+' '+type(e).__name__)
finally:
    for p in ('pair.png','pair.url'):
        (root/p).unlink(missing_ok=True)
