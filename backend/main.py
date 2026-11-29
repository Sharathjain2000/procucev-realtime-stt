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

import models
from database import engine, get_db, SessionLocal

# Automatically creates the 'transcriptions' table in Neon PostgreSQL
models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Real-Time Multilingual STT API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

gemini_client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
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
        response_modalities=[types.LiveModality.TEXT],
        system_instruction=types.Content(
            parts=[
                types.Part.from_text(
                    text=(
                        "You are a strict real-time multilingual speech-to-text transcriber. "
                        "Listen to the user's audio and output ONLY the exact spoken transcription "
                        "in Hindi, English, or mixed Hinglish. Do not answer questions, do not add "
                        "commentary, and do not translate."
                    )
                )
            ]
        ),
    )

    try:
        async with gemini_client.aio.live.connect(
            model="gemini-2.0-flash-exp", config=config
        ) as session:

            async def receive_from_browser():
                try:
                    while True:
                        message = await websocket.receive()
                        if "bytes" in message and message["bytes"]:
                            # Forward raw 16kHz PCM audio bytes to Gemini Live
                            await session.send(
                                input={
                                    "data": message["bytes"],
                                    "mime_type": "audio/pcm;rate=16000",
                                }
                            )
                        elif "text" in message and message["text"]:
                            data = json.loads(message["text"])
                            if data.get("action") == "stop":
                                break
                except WebSocketDisconnect:
                    pass

            async def send_to_browser():
                async for response in session.receive():
                    server_content = response.server_content
                    if server_content and server_content.model_turn:
                        for part in server_content.model_turn.parts:
                            if part.text:
                                transcript_chunks.append(part.text)
                                await websocket.send_json(
                                    {
                                        "type": "transcript",
                                        "text": part.text,
                                    }
                                )

            # Run browser-to-Gemini and Gemini-to-browser streams concurrently
            browser_task = asyncio.create_task(receive_from_browser())
            gemini_task = asyncio.create_task(send_to_browser())

            done, pending = await asyncio.wait(
                [browser_task, gemini_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()

    except Exception as e:
        await websocket.send_json({"type": "error", "message": str(e)})

    finally:
        # Auto-save non-empty transcript to Neon PostgreSQL when session ends
        full_text = "".join(transcript_chunks).strip()
        if full_text:
            db = SessionLocal()
            try:
                new_record = models.Transcription(
                    title=f"Live Session ({full_text[:30]}...)"
                    if len(full_text) > 30
                    else f"Live Session: {full_text}",
                    content=full_text,
                    language="Hindi / English",
                )
                db.add(new_record)
                db.commit()
                db.refresh(new_record)
                await websocket.send_json(
                    {"type": "saved", "id": new_record.id, "content": full_text}
                )
            except Exception:
                pass
            finally:
                db.close()