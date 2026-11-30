# Real-Time Multilingual Speech-to-Text Application

A full-stack real-time speech-to-text web application supporting **English, Hindi, Kannada, Tamil, and Telugu**. It captures low-latency 16kHz PCM audio in the browser via the Web Audio API (`AudioWorklet`), streams binary frames over WebSockets to a FastAPI backend integrated with the **Google Gemini Live API**, and persists transcripts in **PostgreSQL (Neon)**.

---

## Live Demo

- **Frontend (Vercel):** `https://procucev-realtime-stt.vercel.app`
- **Backend API (Render):** `https://procucev-realtime-stt-ojip.onrender.com`
- **API Docs (Swagger UI):** `https://procucev-realtime-stt-ojip.onrender.com/docs`

> **Note:** The FastAPI backend runs on Render's free tier and spins down after 15 minutes of inactivity. Please allow ~30 seconds for the initial cold start on the first request.

---

## Tech Stack

- **Frontend:** Next.js (App Router), React, Web Audio API (`AudioWorkletNode`), Native WebSockets
- **Backend:** Python 3.12, FastAPI, Uvicorn, `google-genai` SDK (`gemini-2.5-flash-native-audio-preview-12-2025`)
- **Database:** PostgreSQL (Neon Serverless) with SQLAlchemy ORM (`pool_pre_ping` & SSL enabled)
- **Deployment:** Vercel (Frontend), Render (Backend), Neon (Database)

---

## Architecture Overview

```text
[Browser Microphone]
       │  (48kHz / 44.1kHz Float32)
       ▼
[AudioWorklet Processor] ──► Downsamples & encodes to 16kHz 16-bit Linear PCM
       │  (Binary WebSocket frames: ws:// or wss://)
       ▼
[FastAPI /ws/transcribe] ──► Streams chunks via session.send_realtime_input()
       │
       ▼
[Gemini Live API]        ──► Returns live input_audio_transcription events
       │
       ▼
[Script Filter & Stream] ──► Restricts output to English, Hindi, Kannada, Tamil & Telugu
       │
       ├──► Streams live text chunks back to Next.js UI
       └──► Persists finalized session to Neon PostgreSQL on Stop