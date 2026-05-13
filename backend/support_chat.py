"""
Support module: AI FAQ chatbot, live-agent relay, WebRTC VoIP signaling.
All endpoints are WebSocket-based and registered on the FastAPI app.
"""

import json
import asyncio
from fastapi import WebSocket, WebSocketDisconnect
from llm_reasoning import run_groq, llm_available

# ═══════════════════════════════════════════
#  FAQ KNOWLEDGE BASE
# ═══════════════════════════════════════════

FAQ_CONTEXT = """
You are a helpful Barclays Trade Operations support assistant. Use the following FAQ knowledge base to answer user questions. 
Whenever a user faces a problem, FIRST try to understand it. Then, provide a clear step-by-step solution within the context of the Trade-AI platform. 
If the user still cannot resolve the issue, or if the user has asked 4 or more questions, cleanly suggest they connect with a human agent by clicking the floating [+] button in the bottom right corner of the chat to start a live text or voice call.

FREQUENTLY ASKED QUESTIONS:

Q: What is UCP 600?
A: UCP 600 (Uniform Customs and Practice for Documentary Credits) is a set of rules published by the International Chamber of Commerce (ICC) that governs Letters of Credit. It standardizes trade finance practices globally and is used by banks, importers, and exporters to ensure smooth documentary credit transactions.

Q: What documents can I upload to the platform?
A: You can upload PDFs, CSV files, Excel spreadsheets (.xls/.xlsx), and images (JPG, JPEG, PNG). Supported document types include Invoices, Purchase Orders, Bills of Lading, and Letters of Credit.

Q: What is a Letter of Credit (LC)?
A: A Letter of Credit is a financial document issued by a bank guaranteeing that a buyer's payment to a seller will be received on time and for the correct amount. If the buyer is unable to make the payment, the bank covers the full or remaining amount.

Q: What is a Bill of Lading (BOL)?
A: A Bill of Lading is a legal document issued by a carrier to a shipper that details the type, quantity, and destination of goods being carried. It serves as a shipment receipt, a contract of carriage, and a document of title.

Q: How does the discrepancy detection work?
A: The platform uses a multi-layered approach: first, rule-based engines check for currency mismatches, date inconsistencies, unauthorized charges, quantity differences, and UCP 600 compliance. Then, an AI layer (powered by Llama) filters false positives and adds deeper analysis including root cause and business impact assessment.

Q: What does the confidence score mean?
A: The confidence score represents the system's assessment of how compliant and consistent your uploaded documents are. A high score means fewer discrepancies were found. It is calculated as 1 minus the risk score.

Q: What is the risk level indicator?
A: The risk level (LOW, MEDIUM, HIGH, CRITICAL) summarizes the overall transaction risk based on the number and severity of discrepancies found across your documents.

Q: What are SWIFT MT707 and MT799 messages?
A: MT707 is a SWIFT message format used for amendments to documentary credits. MT799 is a free-format message used for bank-to-bank communication, often for pre-advice or notifications about trade transactions.

Q: What happens if I upload only one document?
A: When a single document is uploaded, the platform switches to UCP 600 compliance-only mode. It checks the document against international trade rules but cannot perform inter-document matching (which requires at least 2 documents).

Q: How is my data secured?
A: All uploaded documents are encrypted at rest using AES-256 encryption. Documents are only decrypted in memory during analysis and are never stored in plaintext on the server.

Q: What are Incoterms?
A: Incoterms (International Commercial Terms) are a set of 11 rules published by the ICC that define the responsibilities of buyers and sellers in international trade, including shipping, insurance, and customs duties.

Q: What should I do if a discrepancy is found?
A: Review the discrepancy details and recommended resolution actions. Common actions include requesting an LC amendment (MT707), seeking clarification from the counterparty, or requesting missing documents.

Q: Can I analyze multiple transactions at once?
A: Currently, the platform analyzes one transaction (set of documents) at a time. Upload all related documents for a single transaction together for the most accurate analysis.

Q: What is semantic line matching in Evidence Trace?
A: The Evidence Trace section shows how individual data points from different documents were matched. It uses semantic similarity (powered by fuzzy matching algorithms) to find corresponding entries across documents, showing a similarity percentage for each match.

Q: How do I contact support?
A: You're already here! I can help with most questions. If you need further assistance, I can connect you with a live support agent via chat or a voice call using the [+] button below.
"""

# ═══════════════════════════════════════════
#  AI CHATBOT WEBSOCKET
# ═══════════════════════════════════════════

async def ws_support_chat(ws: WebSocket):
    """AI-powered FAQ chatbot over WebSocket."""
    await ws.accept()
    history = []

    try:
        user_message_count = 0
        while True:
            data = await ws.receive_text()
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue
            user_text = msg.get("content", "").strip()
            if not user_text:
                continue

            user_message_count += 1
            history.append({"role": "user", "content": user_text})
            conv = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history[-6:])

            escalation_rule = ""
            if user_message_count >= 4:
                escalation_rule = "The user has sent 4 or more messages. Proactively suggest they connect with a live human agent via the floating [+] button menu in the bottom right corner of the chat."

            prompt = f"""{FAQ_CONTEXT}

CONVERSATION HISTORY:
{conv}

Respond to the user's latest message. If there is a problem, give a step-by-step solution. Be helpful and professional.
{escalation_rule}

ASSISTANT:"""

            if llm_available():
                answer = await asyncio.to_thread(run_groq, prompt, 512)
            else:
                answer = "I'm sorry, the AI service is temporarily unavailable. Would you like to connect with a live agent instead?"

            if not answer:
                answer = "⚠️ Our AI system is currently experiencing extremely high traffic (Groq API Rate Limit Exceeded). Please click the [+] button in the bottom right corner to immediately connect with a Live Human Agent."

            history.append({"role": "assistant", "content": answer})

            await ws.send_text(json.dumps({
                "role": "assistant",
                "type": "message",
                "content": answer
            }))

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[Support WS error] {e}")


# ═══════════════════════════════════════════
#  LIVE AGENT WEBSOCKET RELAY
# ═══════════════════════════════════════════

# Simple in-memory room system
agent_rooms: dict[str, dict] = {}
# Waiting queue: list of user websockets waiting for an agent
waiting_users: list[dict] = []
# Connected agents
connected_agents: list[WebSocket] = []


async def ws_agent_user(ws: WebSocket):
    """User-side of live agent chat."""
    await ws.accept()
    room_id = f"R-{id(ws) % 1000000}-{int(asyncio.get_event_loop().time())}"
    entry = {"ws": ws, "room_id": room_id, "agent_ws": None}

    # Notify user they're in queue
    await ws.send_text(json.dumps({
        "type": "system",
        "content": "You've been added to the support queue. An agent will be with you shortly..."
    }))

    waiting_users.append(entry)

    # Notify all connected agents about new user
    for agent_ws in connected_agents:
        try:
            await agent_ws.send_text(json.dumps({
                "type": "new_user",
                "room_id": room_id,
                "message": "New user waiting for support"
            }))
        except Exception:
            pass

    try:
        while True:
            data = await ws.receive_text()
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue
            msg_type = msg.get("type", "user_message")
            # Relay to agent if connected
            if entry.get("agent_ws"):
                try:
                    await entry["agent_ws"].send_text(json.dumps({
                        "type": msg_type,
                        "room_id": room_id,
                        "content": msg.get("content", "")
                    }))
                except Exception:
                    pass
    except WebSocketDisconnect:
        if entry in waiting_users:
            waiting_users.remove(entry)
        if room_id in agent_rooms:
            del agent_rooms[room_id]


async def ws_agent_panel(ws: WebSocket):
    """Agent-side WebSocket. Agents connect here to receive and respond to chats/calls."""
    await ws.accept()
    connected_agents.append(ws)

    # Send current waiting users (wrapped in try/except to handle dead connections)
    for u in waiting_users:
        try:
            await ws.send_text(json.dumps({
                "type": "new_user",
                "room_id": u["room_id"],
                "message": "User waiting for support"
            }))
        except Exception:
            pass

    # Send current waiting calls (if agent connects after user starts ringing)
    for u in voip_waiting:
        try:
            await ws.send_text(json.dumps({
                "type": "incoming_call",
                "call_id": u["call_id"]
            }))
        except Exception:
            pass

    try:
        while True:
            data = await ws.receive_text()
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue
            action = msg.get("action")

            if action == "accept_chat":
                room_id = msg.get("room_id")
                # Find the waiting user
                user_entry = None
                for u in waiting_users:
                    if u["room_id"] == room_id:
                        user_entry = u
                        break

                if user_entry:
                    user_entry["agent_ws"] = ws
                    agent_rooms[room_id] = user_entry
                    waiting_users.remove(user_entry)

                    # Notify user
                    await user_entry["ws"].send_text(json.dumps({
                        "type": "chat_accepted",
                        "content": "A support agent has joined the chat. How can they help you?"
                    }))
                    # Notify agent
                    await ws.send_text(json.dumps({
                        "type": "chat_accepted",
                        "room_id": room_id
                    }))

            elif action == "send_message":
                room_id = msg.get("room_id")
                content = msg.get("content", "")
                msg_type = msg.get("type", "agent_message")
                if room_id in agent_rooms:
                    user_ws = agent_rooms[room_id]["ws"]
                    try:
                        await user_ws.send_text(json.dumps({
                            "type": msg_type,
                            "content": content
                        }))
                    except Exception:
                        pass

    except WebSocketDisconnect:
        if ws in connected_agents:
            connected_agents.remove(ws)


# ═══════════════════════════════════════════
#  WEBRTC VOIP SIGNALING
# ═══════════════════════════════════════════

voip_waiting: list[dict] = []  # Users waiting for a call to be answered


async def ws_voip_signaling(ws: WebSocket):
    """WebRTC signaling relay for VoIP calls."""
    await ws.accept()
    peer_ws = None
    role = None
    call_entry = None

    try:
        while True:
            data = await ws.receive_text()
            msg = json.loads(data)
            msg_type = msg.get("type")

            if msg_type == "register":
                role = msg.get("role")  # "user" or "agent"

                if role == "user":
                    call_id = f"C-{id(ws) % 1000000}-{int(asyncio.get_event_loop().time())}"
                    call_entry = {"user_ws": ws, "agent_ws": None, "call_id": call_id}
                    voip_waiting.append(call_entry)
                    print(f"[VoIP] User registered for call: {call_id}")

                    # Notify agents about incoming call
                    for agent_ws in connected_agents:
                        try:
                            await agent_ws.send_text(json.dumps({
                                "type": "incoming_call",
                                "call_id": call_id
                            }))
                        except Exception:
                            pass
                elif role == "agent":
                    call_id = msg.get("call_id")
                    # Find matching call
                    for entry in voip_waiting:
                        if entry["call_id"] == call_id:
                            print(f"[VoIP] Agent matched call: {call_id}")
                            entry["agent_ws"] = ws
                            peer_ws = entry["user_ws"]
                            call_entry = entry

                            # Notify user that agent picked up
                            await entry["user_ws"].send_text(json.dumps({
                                "type": "call_accepted"
                            }))
                            await ws.send_text(json.dumps({
                                "type": "call_accepted"
                            }))
                            voip_waiting.remove(entry)
                            break

            elif msg_type in ("offer", "answer", "ice-candidate"):
                # Relay WebRTC signaling to the peer
                if call_entry:
                    if role == "user" and call_entry.get("agent_ws"):
                        peer_ws = call_entry["agent_ws"]
                    elif role == "agent" and call_entry.get("user_ws"):
                        peer_ws = call_entry["user_ws"]

                    if peer_ws:
                        try:
                            # print(f"[VoIP Signaling] {role} -> Peer: {msg_type}")
                            await peer_ws.send_text(json.dumps(msg))
                        except Exception as e:
                            print(f"[VoIP Signaling Error] {e}")

            elif msg_type == "hangup":
                if peer_ws:
                    try:
                        await peer_ws.send_text(json.dumps({"type": "hangup"}))
                    except Exception:
                        pass
                break

    except WebSocketDisconnect:
        # Notify peer about disconnection  
        if peer_ws:
            try:
                await peer_ws.send_text(json.dumps({"type": "hangup"}))
            except Exception:
                pass
        if call_entry and call_entry in voip_waiting:
            voip_waiting.remove(call_entry)


# ═══════════════════════════════════════════
#  VIDEO / SCREEN SHARE WEBRTC PIPELINE
# ═══════════════════════════════════════════

voip_video_waiting = []

async def ws_voip_video_signaling(ws: WebSocket):
    await ws.accept()
    role = None
    call_id = None
    
    def get_partner(current_ws):
        for entry in voip_video_waiting:
            if entry.get("user_ws") == current_ws: return entry.get("agent_ws")
            if entry.get("agent_ws") == current_ws: return entry.get("user_ws")
        return None

    try:
        while True:
            data = await ws.receive_text()
            msg = json.loads(data)
            msg_type = msg.get("type")

            if msg_type == "register":
                role = msg.get("role")
                if role == "user":
                    video_call_id = f"V-{id(ws) % 1000000}-{int(asyncio.get_event_loop().time())}"
                    call_entry = {"user_ws": ws, "agent_ws": None, "call_id": video_call_id}
                    voip_video_waiting.append(call_entry)
                    print(f"[Video] User registered for screen share: {video_call_id}")
                    
                    for agent_ws in connected_agents:
                        try:
                            await agent_ws.send_text(json.dumps({
                                "type": "incoming_screen", 
                                "call_id": video_call_id
                            }))
                        except Exception: pass
                elif role == "agent":
                    target_call_id = msg.get("call_id")
                    for entry in voip_video_waiting:
                        if entry.get("call_id") == target_call_id:
                            print(f"[Video] Agent matched screen share: {target_call_id}")
                            entry["agent_ws"] = ws
                            partner = entry["user_ws"]
                            if partner:
                                await partner.send_text(json.dumps({"type": "agent_joined"}))
                            break
            else:
                partner = get_partner(ws)
                if partner:
                    try:
                        await partner.send_text(data)
                    except Exception as e:
                        print(f"[Video Signaling Relay Error] {e}")
    except Exception as e:
        print(f"[Video WS Loop Error] {e}")
    finally:
        for entry in voip_video_waiting.copy():
            if entry.get("user_ws") == ws or entry.get("agent_ws") == ws:
                partner = get_partner(ws)
                if partner:
                    try:
                        await partner.send_text(json.dumps({"type": "hangup"}))
                    except Exception: pass
                if entry in voip_video_waiting:
                    voip_video_waiting.remove(entry)


# ═══════════════════════════════════════════
#  ROUTE REGISTRATION
# ═══════════════════════════════════════════

def register_support_routes(app):
    """Register all support WebSocket routes on the FastAPI app."""
    app.websocket("/ws/support")(ws_support_chat)
    app.websocket("/ws/agent-user")(ws_agent_user)
    app.websocket("/ws/agent-panel")(ws_agent_panel)
    app.websocket("/ws/voip")(ws_voip_signaling)
    app.websocket("/ws/voip-video")(ws_voip_video_signaling)
