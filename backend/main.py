from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from pydantic import BaseModel

import models
from database import engine, get_db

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