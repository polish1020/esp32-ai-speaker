"""stdio MCP, using the installed mijiaAPI 5.0.0 tools with a private auth store."""
import json, logging, re, os
from pathlib import Path
from functools import wraps
from threading import RLock
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mijiaAPI import mijiaAPI, LoginError
from mijiaAPI import mcp_server as upstream
from mijiaAPI.errors import APIError

root=Path('/var/lib/mijia-mcp')
native=root/'native.json'
legacy=root/'auth.json'
lock=RLock()
logging.getLogger('mijiaAPI').setLevel(logging.WARNING)
server=FastMCP('mijia-api', version='5.0.0')

class XiaomiIO(mijiaAPI):
    def __init__(self):
        super().__init__(legacy)
        self.api_base_url='https://api.io.mi.com/app'
        self.session.headers['Cookie']='userId='+str(self.auth_data['userId'])+';'+self.session.headers['Cookie']
    def _refresh_token(self):
        if not self.available:
            raise LoginError(-1,'XiaomiIO credentials could not be verified')
        return self.auth_data

def ensure_api():
    if upstream._api is None or (native.is_file() and isinstance(upstream._api,XiaomiIO)):
        upstream._api=mijiaAPI(native) if native.is_file() else XiaomiIO()

def pick(item, keys):
    return {k:item[k] for k in keys.split() if k in item}

def safe_result(name, raw):
    if name=='list_devices':
        data=[pick(d,'did name model spec_type isOnline home_id home room') for d in json.loads(raw)]
    elif name=='list_homes':
        data=[dict(pick(h,'id name'),roomlist=[pick(r,'id name') for r in h.get('roomlist',[])]) for h in json.loads(raw)]
    elif name=='list_scenes':
        data=[pick(s,'scene_id home_id name') for s in json.loads(raw)]
    else:
        return raw
    return json.dumps(data,ensure_ascii=False)

def register(name):
    original=getattr(upstream,name)
    @wraps(original)
    def tool(*args,**kwargs):
        with lock:
            try:
                ensure_api()
                if name=='get_device_spec':
                    spec=kwargs.get('spec_type',args[0] if args else '')
                    if not re.fullmatch(r'urn:miot-spec-v2:[a-zA-Z0-9._:-]{1,200}',spec):
                        raise ToolError('请使用设备列表返回的 spec_type。')
                return safe_result(name,original(*args,**kwargs))
            except ToolError:
                raise
            except (LoginError,RuntimeError):
                raise ToolError('米家授权暂时无法验证，请检查网络和登录状态。') from None
            except APIError as ex:
                code=re.match(r'code: (-?\d+)',str(ex))
                raise ToolError('米家请求失败 '+(code[1] if code else '')) from None
            except Exception as ex:
                raise ToolError('米家未确认结果，请先查询设备状态再操作。'+type(ex).__name__) from None
    if name=='list_homes':
        tool.__doc__='列出米家家庭和房间的名称和 ID。'
    server.tool(tool)

for name in ('list_homes','list_devices','list_scenes','get_device_spec','get_device_properties',
             'set_device_property','run_device_action','run_scene','get_statistics'):
    register(name)
if __name__=='__main__':
    server.run(transport='stdio',show_banner=False)
