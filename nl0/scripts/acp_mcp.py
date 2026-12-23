"""One loopback MCP endpoint per ACP session. Only the owning stage runs tools."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading

SERVER = 'yui_stage'


def content(response):
    """Convert the same saved native tool result, including optional PDF images."""
    if 'error' in response:
        return {'error':response['error']}
    value = response['result']
    items = []
    for item in value['contentItems']:
        if item['type']=='inputText':
            items.append({'type':'text','text':item['text']})
        else:
            items.append({'type':'image','data':item['imageUrl'].split(',',1)[1],'mimeType':'image/png'})
    return {'result':{'isError':not value['success'],'content':items}}


class Bridge:
    def __init__(self, stage):
        self.stage = stage
        self.path = '/'+secrets.token_hex(24)+'/mcp'
        self.closing = threading.Event()
        self.catalog = [{key:tool[key] for key in ('name','description','inputSchema')}
                        for tool in getattr(stage,'native_tools',stage.tools)]
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass  # The request path is a per-session capability.

            def send_json(self, code, value=None):
                body = json.dumps(value,ensure_ascii=False).encode() if value is not None else b''
                self.send_response(code)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def do_GET(self):
                try:self.send_json(405 if self.path==owner.path else 404)
                except ConnectionError:pass  # Client closed its optional event stream.

            def do_DELETE(self):
                self.send_json(204 if self.path==owner.path else 404)

            def do_POST(self):
                if self.path!=owner.path:
                    return self.send_json(404)
                try:
                    length = int(self.headers.get('Content-Length',0))
                    if length<=0:raise ValueError()
                    request = json.loads(self.rfile.read(length))
                    if not isinstance(request,dict):raise ValueError()
                except (TypeError,ValueError):
                    return self.send_json(400)
                mid = request.get('id')
                if mid is None:return self.send_json(202)
                def reply(response):
                    self.send_json(200,{'jsonrpc':'2.0','id':mid,**response})
                owner.handle(request,reply)

        self.http = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread = threading.Thread(target=self.http.serve_forever,args=(0.05,),daemon=True)
        self.thread.start()

    @property
    def descriptor(self):
        return {'type':'http','name':SERVER,'headers':[],
                'url':f'http://127.0.0.1:{self.http.server_port}{self.path}'}

    def close(self):
        self.closing.set()
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()

    def handle(self, request, reply):
        method = request.get('method')
        params = request.get('params') or {}
        if not isinstance(params,dict):
            return reply({'error':{'code':-32602,'message':'Expected MCP parameters'}})
        if method in ('initialize','server/discover'):
            return reply({'result':{'protocolVersion':params.get('protocolVersion','2025-11-25'),
                'capabilities':{'tools':{}},'serverInfo':{'name':SERVER,'version':'1.0'}}})
        if method=='ping':return reply({'result':{}})
        if method=='tools/list':return reply({'result':{'tools':self.catalog}})
        if method!='tools/call':
            return reply({'error':{'code':-32601,'message':'Unsupported MCP method'}})
        stage = self.stage
        name, args = params.get('name'),params.get('arguments',{})
        turn = getattr(stage,'active_turn_id',None)
        if (not turn or stage.acp.prompt_id is None or stage.submission_closed or self.closing.is_set()
                or not isinstance(name,str) or name not in stage.tool_names or not isinstance(args,dict)):
            return reply({'error':{'code':-32602,'message':'Unavailable role tool or inactive turn'}})
        # The HTTP worker only transfers the request. Keep contextvars, budgets,
        # cancellation and all stateful proof operations on the role thread.
        key = json.dumps([stage.thread_id,turn,request['id']])
        call = 'mcp-'+hashlib.sha256(key.encode()).hexdigest()
        finished = threading.Event()
        def deliver(response):
            try:reply(content(response))
            finally:finished.set()
        stage.inbox.put({'id':call,'method':'item/tool/call','_mcp_reply':deliver,'params':{
            'threadId':stage.thread_id,'turnId':turn,'callId':call,'tool':name,'arguments':args}})
        while not finished.wait(.2):
            if self.closing.is_set():return
