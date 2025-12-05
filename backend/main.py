import os
import asyncio
import queue
import threading
import json
import base64
import uuid
from typing import Generator

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from pathlib import Path

import assemblyai as aai
from assemblyai.streaming.v3 import (
    StreamingClient,
    StreamingClientOptions,
    StreamingEvents,
    StreamingParameters,
    TurnEvent,
    StreamingError
)
import google.generativeai as genai
import websockets

# Load environment variables
env_path = Path(__file__).parent / '.env'
load_dotenv(dotenv_path=env_path)

# Configuration
ASSEMBLYAI_API_KEY = os.getenv("ASSEMBLYAI_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MURF_API_KEY = os.getenv("MURF_API_KEY")

genai.configure(api_key=GEMINI_API_KEY)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

model = genai.GenerativeModel('gemini-2.0-flash')

# Helper to bridge sync callbacks to async websocket
def run_async(coro, loop):
    asyncio.run_coroutine_threadsafe(coro, loop)

class MurfTTSHandler:
    def __init__(self, websocket_client: WebSocket):
        self.ws_client = websocket_client
        self.murf_ws = None
        self.voice_id = "Ronnie" # Or "Ken", "Ananya" if supported for Falcon hi-IN
        self.locale = "en-IN"
        self.sample_rate = 24000
        self.is_connected = False

    async def connect(self):
        try:
            # Note: Docs specify 'api_key' (underscore), previous code had 'api-key'
            url = f"wss://global.api.murf.ai/v1/speech/stream-input?api_key={MURF_API_KEY}&model=FALCON&sample_rate={self.sample_rate}&channel_type=MONO&format=PCM"
            
            # Reverting extra_headers as it caused a crash. Using query param is sufficient.
            self.murf_ws = await websockets.connect(url)
            self.is_connected = True
            print("Connected to Murf TTS")
            
            # Send initial voice config
            # Simplified config to test if defaults work
            voice_config = {
                "voice_config": {
                    "voiceId": self.voice_id,
                    "multiNativeLocale": "en-US", # Testing en-US first
                    "sampleRate": self.sample_rate
                }
            }
            print(f"Murf Sending Config: {json.dumps(voice_config)}")
            await self.murf_ws.send(json.dumps(voice_config))
            
            # small delay to allow config to be processed
            await asyncio.sleep(0.5)
            
            # Start receiver loop
            asyncio.create_task(self.receive_loop())
            
        except Exception as e:
            print(f"Murf Connection Error: {e}")
            self.is_connected = False

    async def check_connection(self):
        if not self.is_connected or not self.murf_ws:
            await self.connect()

    async def stream_text(self, text, context_id, is_end=False):
        # Avoid connecting if we know the key is bad (optional optimization, but let's just try)
        await self.check_connection()
        if self.is_connected and self.murf_ws:
            payload = {
                "text": text,
                "context_id": context_id,
                "end": is_end
            }
            try:
                # print(f"Murf Sending Text: {json.dumps(payload)}")
                await self.murf_ws.send(json.dumps(payload))
            except Exception as e:
                print(f"Error sending to Murf: {e}")
                self.is_connected = False

    async def send_voice_config(self, context_id):
        if self.is_connected and self.murf_ws:
            voice_config = {
                "voice_config": {
                    "voiceId": self.voice_id,
                    "multiNativeLocale": self.locale, # Switching back to locale (hi-IN) or en-US as needed
                    "style": "Conversation",
                    "rate": 0,
                    "pitch": 0,
                    "variation": 1,
                    "sampleRate": self.sample_rate 
                },
                "context_id": context_id
            }
            print(f"Murf Sending Config for {context_id}: {json.dumps(voice_config)}")
            try:
                await self.murf_ws.send(json.dumps(voice_config))
            except Exception as e:
                print(f"Error sending config to Murf: {e}")

    async def clear_context(self, context_id):
        if self.is_connected and self.murf_ws:
            payload = {
                "context_id": context_id,
                "clear": True
            }
            try:
                await self.murf_ws.send(json.dumps(payload))
            except Exception as e:
                print(f"Error sending clear to Murf: {e}")

    async def receive_loop(self):
        try:
            async for message in self.murf_ws:
                # Debug: Print raw message to see handshake/errors
                # print(f"Murf Raw Message: {message[:200]}...") 
                
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    print("Murf: Received non-JSON message")
                    continue
                
                if "audio" in data:
                    print("Murf: Received Audio Chunk")
                    await self.ws_client.send_json({
                        "type": "audio", 
                        "data": data["audio"], 
                        "context_id": data.get("context_id")
                    })
                elif "detail" in data:
                    print(f"Murf Error/Detail: {data['detail']}")
                elif "warning" in data:
                     print(f"Murf Warning: {data['warning']}")
                # else:
                #    print(f"Murf Info: {data}")

        except Exception as e:
            print(f"Murf Receive Error: {e}")
        finally:
            self.is_connected = False

    async def close(self):
        if self.murf_ws:
            try:
                await self.murf_ws.close()
            except:
                pass

# Global state to track current turn for interruption
current_turn_id = None

from backend.agents.graph import app_graph
from langchain_core.messages import HumanMessage

# ... (Previous code remains)

async def process_user_input(websocket: WebSocket, text: str, chat_session, murf_handler: MurfTTSHandler):
    global current_turn_id
    try:
        # Echo user
        await websocket.send_json({"type": "user", "text": text})
        
        # Generate context ID for this turn
        turn_id = str(uuid.uuid4())
        current_turn_id = turn_id
        
        # Initialize Voice Config for this new context
        await murf_handler.send_voice_config(turn_id)
        
        # LangGraph Invocation
        inputs = {"messages": [HumanMessage(content=text)]}
        
        # Unfortunately, LangGraph default stream might yield state updates, not token chunks.
        # For low-latency TTS, we ideally want token streaming from the final 'empathy' node.
        # However, getting that from a graph is complex.
        # For this Hackathon/Proof-of-Concept, let's wait for the full response 
        # (since Gemini is fast) or check if we can stream the final node.
        # Simplest approach first: Get full text, then stream context to Murf (it supports it).
        
        result = await app_graph.ainvoke(inputs)
        full_response_msg = result['messages'][-1]
        full_response = full_response_msg.content
        
        print(f"Agent (LangGraph): {full_response}")
        
        # Check interruption before sending
        if current_turn_id != turn_id:
             print("Interrupted before TTS")
             return

        # Send to UI (text)
        await websocket.send_json({"type": "agent_final", "text": full_response})
        
        # Send to Murf (Audio)
        # We can send it in one go since we have the full text, 
        # or split it if it's long. Murf streaming endpoint handles sentence fragments well.
        await murf_handler.stream_text(full_response, turn_id, is_end=True)
        
    except Exception as e:
        print(f"LangGraph/Murf Error: {e}")
        await websocket.send_json({"type": "error", "text": str(e)})

class AssemblyAIHandler:
    def __init__(self, loop, websocket: WebSocket, chat_session, murf_handler: MurfTTSHandler):
        self.loop = loop
        self.websocket = websocket
        self.chat_session = chat_session
        self.murf_handler = murf_handler
        self.audio_queue = queue.Queue()
        self.stop_event = threading.Event()

    def on_open(self, client, event):
        print(f"AssemblyAI Session Started: {event.id}")

    def on_data(self, client, event: TurnEvent):
        # Detect start of user speech to trigger interruption
        if event.transcript and not event.end_of_turn:
             # Basic interruption on any partial transcript
             # Might be too sensitive? Let's try.
             run_async(self.handle_interruption(), self.loop)

        if event.end_of_turn:
            print(f"User (Turn End): {event.transcript}")
            if event.transcript.strip():
                run_async(
                    process_user_input(self.websocket, event.transcript, self.chat_session, self.murf_handler), 
                    self.loop
                )

    async def handle_interruption(self):
        global current_turn_id
        if current_turn_id:
            print("Interrupting agent...")
            await self.websocket.send_json({"type": "interrupt"})
            await self.murf_handler.clear_context(current_turn_id)
            current_turn_id = None # Reset so we don't clear again multiple times or send more chunks

    def on_error(self, client, error: StreamingError):
        print(f"AssemblyAI Error: {error}")

    def on_close(self, client, event):
        print("AssemblyAI Session Closed")

    def audio_generator(self):
        while not self.stop_event.is_set():
            try:
                chunk = self.audio_queue.get(timeout=0.5)
                if chunk is None:
                    break
                yield chunk
            except queue.Empty:
                continue

    def run(self):
        try:
            client = StreamingClient(
                StreamingClientOptions(
                    api_key=ASSEMBLYAI_API_KEY,
                    api_host="streaming.assemblyai.com",
                )
            )

            client.on(StreamingEvents.Begin, self.on_open)
            client.on(StreamingEvents.Turn, self.on_data)
            client.on(StreamingEvents.Error, self.on_error)
            client.on(StreamingEvents.Termination, self.on_close)

            print("Connecting to AssemblyAI...")
            client.connect(
                StreamingParameters(
                    sample_rate=16000,
                    encoding="pcm_s16le",
                    format_turns=False
                )
            )
            
            print("Streaming audio...")
            client.stream(self.audio_generator())
        except Exception as e:
            print(f"Handler Run Error: {e}")
        finally:
            client.disconnect(terminate=True)

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    print("Client connected")
    
    loop = asyncio.get_running_loop()
    chat_session = model.start_chat(history=[])
    
    murf_handler = MurfTTSHandler(websocket)
    await murf_handler.connect()
    
    handler = AssemblyAIHandler(loop, websocket, chat_session, murf_handler)
    
    handler_thread = threading.Thread(target=handler.run)
    handler_thread.start()

    try:
        while True:
            data = await websocket.receive_bytes()
            handler.audio_queue.put(data)
            
    except WebSocketDisconnect:
        print("Client disconnected")
    except Exception as e:
        print(f"Connection error: {e}")
    finally:
        handler.stop_event.set()
        handler.audio_queue.put(None) 
        handler_thread.join()
        await murf_handler.close()
        try:
            await websocket.close()
        except:
            pass
