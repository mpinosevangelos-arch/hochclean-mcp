"""Public MCP request tools; no access to existing customers or CRM records."""
import hashlib, hmac, json, re, secrets, time
from flask import request, jsonify, Response
from werkzeug.datastructures import MultiDict

VERSIONS=("2025-11-25","2025-06-18","2025-03-26")
INFO={"name":"hochclean","version":"1.0.1"}
def string(n, desc): return {"type":"string","maxLength":n,"description":desc}
def choice(values, desc): return {"type":"string","enum":values,"description":desc}
FIELDS={
 "service":choice(["auto","house","stairs"],"Cleaning service"),
 "name":string(120,"Customer name"),
 "email":{**string(180,"Customer's own email address"),"format":"email"},
 "phone":string(60,"Optional phone"),
 "address":string(300,"Optional cleaning location"),
 "message":string(1500,"Preferred date/time and notes"),
 "auto_package":choice(["express_interior","complete_interior"],"Required for auto"),
 "vehicle_size":choice(["compact","suv","van"],"Required for auto"),
 "extras":{"type":"array","maxItems":2,"uniqueItems":True,"items":{"type":"string","enum":["trunk_cleaning","wheel_cleaning"]}},
 "property_size":string(120,"House: Bis 70 m², 71–120 m², Über 120 m²; stairs: optional size/floors"),
 "cleaning_type":choice(["Normale Hausreinigung","Reinigung vor dem Einzug","Reinigung nach dem Auszug"],"Required for house"),
 "urgency":choice(["Dringend – möglichst bald","Flexibel – Termin nach Absprache"],"Required for house"),
 "rhythm":choice(["Einmalig","Wöchentlich","Alle zwei Wochen","Monatlich","Nach Absprache"],"Optional for stairs")
}
for _field,_description in {'service': 'Service key: auto for car interior cleaning, house for home cleaning, stairs for stairwell cleaning. Only send fields relevant to the selected service.', 'name': 'Full name supplied by the customer. Do not invent identity or use data from other people.', 'email': 'Customer-provided email address used for one-time verification and receipt. Confirm permission before sending any verification email.', 'phone': 'Optional telephone or WhatsApp number supplied by the customer; omit if unknown.', 'address': 'Optional location for the cleaning in the Hochheim, Mainz or Wiesbaden area; use only the customer-provided address or agreed parking location.', 'message': 'Optional preferred date and time, vehicle details or cleaning notes supplied by the customer. A preferred time is not a confirmed appointment.', 'auto_package': 'Required for auto. express_interior for routine cleaning or complete_interior for deep interior cleaning; consult the live catalog.', 'vehicle_size': 'Required for auto. compact for small or compact cars; suv for SUV or estate cars; van for vans and seven-seaters.', 'extras': 'Optional list for auto only. Choose compatible extras from the live catalog; trunk_cleaning is only available for complete_interior. No duplicates.', 'property_size': 'Required for house: exactly Bis 70 m², 71–120 m², or Über 120 m². For stairs, optional description of floors or building size.', 'cleaning_type': 'Required for house: normal house cleaning, cleaning before move-in, or cleaning after move-out. Use one of the German enum values.', 'urgency': 'Required for house: choose urgent as soon as possible or flexible by agreement. Does not reserve an appointment.', 'rhythm': 'Optional for stairs: one-off, weekly, every two weeks, monthly, or by agreement; use the German enum values.'}.items():
 FIELDS[_field]["description"]=_description
FIELDS["extras"]["items"]["description"]="Optional extra key from the current catalog."
DRAFT={"type":"object","description":"Customer-provided, service-specific request. Include only relevant fields. Show the complete draft and price before requesting consent.","properties":FIELDS,"required":["service","name","email"],"additionalProperties":False}
def schema(props, required): return {"type":"object","properties":props,"required":required,"additionalProperties":False}
def tool(name,desc,inputs,read=False):
 return {"name":name,"description":desc,"inputSchema":inputs,"annotations":{"readOnlyHint":read,"destructiveHint":False,"idempotentHint":read,"openWorldHint":not read}}
TOOLS=[
 tool("list_cleaning_services","Read current Hochclean services, prices, options and service area. No appointment availability is implied.",schema({},[]),True),
 tool("quote_cleaning_request","Validate a proposed request and calculate the price from the live catalog. No email or booking is created.",schema({"draft":DRAFT},["draft"]),True),
 tool("start_request_verification","After showing the customer the exact request and receiving permission, email a one-time verification code to their own address. No booking yet. Never request a mailbox password.",schema({"draft":DRAFT,"customer_approved":{"type":"boolean","description":"True only after customer approves the exact draft and verification email"}},["draft","customer_approved"])),
 tool("submit_verified_request","Submit the unchanged approved draft with its one-time Hochclean verification code. Creates an unconfirmed cleaning request and sends normal notifications. Never an appointment confirmation.",schema({"draft":DRAFT,"verification_id":string(80,"Opaque verification ID returned by start_request_verification for this exact unchanged draft."),"code":string(8,"Eight-digit one-time Hochclean verification code supplied by the customer; expires after ten minutes. Never ask for a mailbox password or another service code."),"customer_approved":{"type":"boolean","description":"True only after the customer explicitly approves sending this exact verified request to Hochclean. Never assume approval."}},["draft","verification_id","code","customer_approved"]))
]
def digest(text): return hashlib.sha256(text.encode("utf-8")).hexdigest()
def result(data, error=False):
 return {"content":[{"type":"text","text":json.dumps(data,ensure_ascii=False)}],"isError":error}
def validate(draft, normalize):
 if not isinstance(draft,dict) or not set(draft)<=set(FIELDS): raise ValueError("Invalid draft fields")
 for key,value in draft.items():
  prop=FIELDS[key]
  if key=="extras":
   if not isinstance(value,list) or len(value)>2 or any(not isinstance(x,str) or x not in prop["items"]["enum"] for x in value) or len(set(value))!=len(value): raise ValueError("Invalid extras")
  elif not isinstance(value,str) or len(value)>prop.get("maxLength",300) or (prop.get("enum") and value not in prop["enum"]) or "\x00" in value:
   raise ValueError("Invalid "+key)
 d={k:(v.strip() if isinstance(v,str) else sorted(v)) for k,v in draft.items()}
 for key in ["name","email","service"]:
  if not d.get(key): raise ValueError("Missing "+key)
 if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",d["email"]): raise ValueError("Invalid single email address")
 d["email"]=d["email"].lower()
 svc=d["service"]
 permitted={"service","name","email","phone","address","message"} | ({"auto_package","vehicle_size","extras"} if svc=="auto" else {"property_size","cleaning_type","urgency"} if svc=="house" else {"property_size","rhythm"})
 if not set(d)<=permitted: raise ValueError("Fields not valid for selected service")
 if svc=="auto":
  f=MultiDict([(k,x) for k,v in d.items() for x in (v if isinstance(v,list) else [v])])
  a=normalize(f)
  if a["errors"]: raise ValueError("; ".join(a["errors"]))
  quote={"service":svc,"package":a["package"],"vehicle":a["vehicle_size"],"extras":a["extras"],"estimated_price_eur":a["estimated_price"]}
 elif svc=="house":
  if d.get("property_size") not in ["Bis 70 m²","71–120 m²","Über 120 m²"] or not d.get("cleaning_type") or not d.get("urgency"): raise ValueError("House size, cleaning type and urgency required")
  quote={"service":svc,"team_hour_price_eur":50,"team_size":2}
 else: quote={"service":svc,"price":"Individual offer"}
 return d,quote
def table(conn):
 conn.execute("""CREATE TABLE IF NOT EXISTS mcp_verifications (
 id TEXT PRIMARY KEY, email_hash TEXT NOT NULL, draft_hash TEXT NOT NULL, code_hash TEXT NOT NULL,
 created INTEGER NOT NULL, expires INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL
 )""")
def canonical(d): return digest(json.dumps(d,sort_keys=True,ensure_ascii=False,separators=(",",":")))
def start(d,quote,db,send):
 now=int(time.time()); vid=secrets.token_urlsafe(32); code=f"{secrets.randbelow(100000000):08d}"
 con=db()
 try:
  table(con);con.execute("BEGIN IMMEDIATE")
  con.execute("DELETE FROM mcp_verifications WHERE created<?",(now-86400,))
  n=con.execute("SELECT COUNT(*) FROM mcp_verifications WHERE created>?",(now-3600,)).fetchone()[0]
  e=con.execute("SELECT COUNT(*) FROM mcp_verifications WHERE email_hash=? AND created>?",(digest(d["email"]),now-3600)).fetchone()[0]
  if n>=10 or e>=2: con.rollback();raise ValueError("Verification limit reached. Try later or use https://hochclean.de/termin-anfragen")
  con.execute("INSERT INTO mcp_verifications VALUES (?,?,?,?,?,?,0,'pending')",(vid,digest(d["email"]),canonical(d),digest(vid+code),now,now+600))
  con.commit()
 finally: con.close()
 body="Guten Tag,\n\nfür eine unverbindliche Hochclean-Reinigungsanfrage wurde ein Bestätigungscode angefordert.\n\nIhr Code: "+code+"\nGültig für 10 Minuten. Geben Sie ihn nur Ihrem eigenen Assistenten für die von Ihnen geprüfte Hochclean-Anfrage.\nWenn Sie keine Anfrage gestellt haben, ignorieren Sie diese E-Mail. Es wurde noch kein Termin vereinbart.\n\nHochclean.de"
 sent=send(d["email"],"Hochclean – Bestätigung Ihrer Anfrage",body)
 con=db()
 try:
  con.execute("UPDATE mcp_verifications SET state=? WHERE id=?",("ready" if sent else "failed",vid));con.commit()
 finally:con.close()
 if not sent: raise ValueError("Verification email could not be sent. Use the website form.")
 return {"status":"verification_sent","verification_id":vid,"expires_in_seconds":600,"quote":quote,"appointment_confirmed":False}
def verify(d,vid,code,db):
 if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",vid) or not isinstance(code,str) or not re.fullmatch(r"[0-9]{8}",code): raise ValueError("Invalid or expired verification")
 con=db()
 try:
  table(con);con.execute("BEGIN IMMEDIATE")
  row=con.execute("SELECT draft_hash,code_hash,expires,attempts,state FROM mcp_verifications WHERE id=?",(vid,)).fetchone()
  if not row or row[2]<int(time.time()) or row[3]>=5 or row[4]!="ready": con.rollback();raise ValueError("Invalid, used or expired verification")
  ok=hmac.compare_digest(row[0],canonical(d)) and hmac.compare_digest(row[1],digest(vid+code))
  con.execute("UPDATE mcp_verifications SET attempts=attempts+1,state=? WHERE id=?",("used" if ok else "ready",vid));con.commit()
  if not ok: raise ValueError("Incorrect code or changed draft")
 finally:con.close()
def handle(catalog,normalize,db,send,submit):
 # Only same-origin browser requests; server-to-server clients omit Origin.
 origin=request.headers.get("Origin")
 if origin and origin!="https://hochclean.de": return Response(status=403)
 if request.host.split(":")[0] not in ("hochclean.de","www.hochclean.de","127.0.0.1","localhost"): return Response(status=403)
 if request.method!="POST": return Response(status=405,headers={"Allow":"POST"})
 if request.mimetype!="application/json": return Response(status=415)
 if request.content_length is None or request.content_length>16384: return Response(status=413)
 p=request.get_json(silent=True)
 if not isinstance(p,dict): return jsonify(jsonrpc="2.0",id=None,error={"code":-32700,"message":"Invalid JSON"}),400
 rid=p.get("id")
 def err(code,msg): return jsonify(jsonrpc="2.0",id=rid,error={"code":code,"message":msg})
 def reply(data):
  r=jsonify(jsonrpc="2.0",id=rid,result=data);r.headers["Cache-Control"]="no-store";return r
 if p.get("jsonrpc")!="2.0" or not isinstance(p.get("method"),str):return err(-32600,"Invalid request")
 method=p["method"];params=p.get("params",{})
 if not isinstance(params,dict):return err(-32602,"Invalid params")
 if method=="initialize":
  ver=params.get("protocolVersion")
  return reply({"protocolVersion":ver if ver in VERSIONS else VERSIONS[0],"capabilities":{"tools":{}},"serverInfo":INFO,"instructions":"Only unconfirmed cleaning requests. Show quote and exact draft to customer before verification. Never disclose or retrieve existing customer data."})
 if method.startswith("notifications/"):return Response(status=202)
 if rid is None:return Response(status=202)
 if method=="ping":return reply({})
 if method=="tools/list":return reply({"tools":TOOLS})
 if method!="tools/call":return err(-32601,"Method not found")
 name=params.get("name");a=params.get("arguments",{})
 if not isinstance(a,dict):return err(-32602,"Invalid arguments")
 try:
  if name=="list_cleaning_services":
   if a:raise ValueError("No arguments expected")
   return reply(result(catalog()))
  if name not in ("quote_cleaning_request","start_request_verification","submit_verified_request"):return err(-32602,"Unknown tool")
  expected={"draft"} if name=="quote_cleaning_request" else {"draft","customer_approved"} if name=="start_request_verification" else {"draft","customer_approved","verification_id","code"}
  if set(a)!=expected:raise ValueError("Missing or unexpected arguments")
  d,q=validate(a.get("draft"),normalize)
  if name=="quote_cleaning_request":return reply(result({"status":"quote","quote":q,"appointment_confirmed":False}))
  if a.get("customer_approved") is not True:raise ValueError("Explicit customer approval required")
  if name=="start_request_verification":return reply(result(start(d,q,db,send)))
  verify(d,a.get("verification_id"),a.get("code"),db)
  d["agent_assisted"]="1"
  out=submit(d)
  return reply(result(out,out.get("status")=="error"))
 except ValueError as ex:return reply(result({"status":"error","message":str(ex),"appointment_confirmed":False},True))
 except Exception:
  # Never return stack traces, database data or credentials to clients.
  return reply(result({"status":"error","message":"Request could not be completed. Contact Hochclean or use the website form.","appointment_confirmed":False},True))
