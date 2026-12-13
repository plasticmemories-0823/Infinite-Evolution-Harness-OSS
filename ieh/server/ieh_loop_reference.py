"""A bounded offline reference provider, not an LLM, Dot seat, or external service."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ieh_loop_witness import decode_json
from ieh_support import loads

def solve(req):
    data=dict(req["previous"])
    failed=set(req["feedback"]["failed"])
    for c in req["checks"]:
        if c["id"] not in failed: continue
        name,kind,v=c["artifact"],c["kind"],c["value"]
        if kind=="text-equals": data[name]=v
        elif kind=="text-contains": data[name]=data.get(name,"")+v+"\n"
        elif kind=="text-excludes": data[name]=data.get(name,"").replace(v,"")
        elif kind=="min-bytes": data[name]=data.get(name,"")+"."*max(0,v-len(data.get(name,"").encode()))
        elif kind=="json-equals":
            doc=decode_json(data.get(name,""))
            parts=c["pointer"].split("/")[1:]
            if not parts: doc=v
            else:
                if not isinstance(doc,dict): doc={}
                node=doc
                for k in parts[:-1]:
                    if type(node.get(k)) is not dict: node[k]={}
                    node=node[k]
                node[parts[-1]]=v
            data[name]=json.dumps(doc,sort_keys=True,ensure_ascii=False)
        break
    return {"reply":"Reference provider returned an artifact for independent verification.","artifacts":data}

if __name__=="__main__":
    req=loads(sys.stdin.buffer.read(256001),256000,"invalid_provider_request")
    print(json.dumps(solve(req),ensure_ascii=True))
