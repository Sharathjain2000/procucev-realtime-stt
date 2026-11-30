import os
import asyncio
import json
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from pydantic import BaseModel
from google import genai
from google.genai import types
from dotenv import load_dotenv
from datetime import datetime

import models
from database import engine, get_db, SessionLocal

# Automatically creates the 'transcriptions' table in Neon PostgreSQL
models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Real-Time Multilingual STT API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://<your-exact-vercel-url>.vercel.app",
        ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

gemini_api_key = os.getenv("GEMINI_API_KEY")
if not gemini_api_key:
    raise RuntimeError("GEMINI_API_KEY is not set in environment")

gemini_client = genai.Client(
    api_key=gemini_api_key,
    http_options={"api_version": "v1alpha"},
)

class TranscriptionCreate(BaseModel):
    title: str
    content: str
    language: str = "Hindi / English"

class TranscriptionUpdate(BaseModel):
    title: str
    content: str

@app.get("/")
def health_check():
    return {"status": "running"}

@app.post("/api/transcriptions")
def create_transcription(item: TranscriptionCreate, db: Session = Depends(get_db)):
    db_item = models.Transcription(
        title=item.title, content=item.content, language=item.language
    )
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item

@app.get("/api/transcriptions")
def get_transcriptions(db: Session = Depends(get_db)):
    return db.query(models.Transcription).order_by(models.Transcription.created_at.desc()).all()

@app.put("/api/transcriptions/{item_id}")
def update_transcription(item_id: int, item: TranscriptionUpdate, db: Session = Depends(get_db)):
    db_item = db.query(models.Transcription).filter(models.Transcription.id == item_id).first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Transcription not found")
    db_item.title = item.title
    db_item.content = item.content
    db.commit()
    db.refresh(db_item)
    return db_item

@app.delete("/api/transcriptions/{item_id}")
def delete_transcription(item_id: int, db: Session = Depends(get_db)):
    db_item = db.query(models.Transcription).filter(models.Transcription.id == item_id).first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Transcription not found")
    db.delete(db_item)
    db.commit()
    return {"message": "Deleted successfully"}

@app.websocket("/ws/transcribe")
async def websocket_transcribe(websocket: WebSocket):
    await websocket.accept()
    transcript_chunks: list[str] = []

    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription={},
        system_instruction=types.Content(
            parts=[
                types.Part.from_text(
                    text=(
                       "You are a strict speech-to-text transcriber supporting ONLY five languages: "
                        "English, Hindi, Kannada, Tamil, and Telugu. "
                        "Transcribe spoken words strictly in their native script "
                        "(Latin for English, Devanagari for Hindi, Kannada script for Kannada, "
                        "Tamil script for Tamil, Telugu script for Telugu). "
                        "NEVER output Urdu, Arabic, Gujarati, Bengali, Punjabi, or any other language script. "
                        "Do not speak back, translate, or answer questions."
                    )
                )
            ]
        ),
    )

    try:
        async with gemini_client.aio.live.connect(
            model="gemini-2.5-flash-native-audio-preview-12-2025",
            config=config,
        ) as session:

            async def receive_from_browser():
                try:
                    while True:
                        message = await websocket.receive()
                        if message.get("bytes"):
                            await session.send_realtime_input(
                                audio=types.Blob(
                                    data=message["bytes"],
                                    mime_type="audio/pcm;rate=16000",
                                )
                            )
                        elif message.get("text"):
                            data = json.loads(message["text"])
                            if data.get("action") == "stop":
                                break
                except WebSocketDisconnect:
                    pass

            async def send_to_browser():
                async for response in session.receive():
                    server_content = response.server_content
                    if server_content and server_content.input_transcription:
                        chunk = server_content.input_transcription.text
                        if chunk:
                            transcript_chunks.append(chunk)
                            await websocket.send_json({"type": "transcript", "text": chunk})

            browser_task = asyncio.create_task(receive_from_browser())
            gemini_task = asyncio.create_task(send_to_browser())

            done, pending = await asyncio.wait(
                [browser_task, gemini_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()

    except Exception as e:
        print(f"Gemini Live WebSocket error: {e}")
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass

    finally:
        full_transcript = "".join(transcript_chunks).strip()
        if full_transcript:
            db = SessionLocal()
            try:
                new_record = models.Transcription(
                    title=f"Live Session ({datetime.now().strftime('%b %d, %H:%M')})",
                    content=full_transcript,
                    language="Hindi / English",
                )
                db.add(new_record)
                db.commit()
                db.refresh(new_record)
                await websocket.send_json({"type": "saved", "id": new_record.id})
            except Exception as db_err:
                print(f"DB save error: {db_err}")
            finally:
                db.close()
        else:
            try:
                await websocket.send_json({"type": "empty"})
            except Exception:
                pass

        try:
            await websocket.close()
        except Exception:
            pass