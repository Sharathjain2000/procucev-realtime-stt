"use client";

import { useState, useEffect, useRef } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL;
const WS_URL = process.env.NEXT_PUBLIC_WS_URL;

function downsampleTo16kPCM(float32Array, inputSampleRate) {
  const targetRate = 16000;
  const ratio = inputSampleRate / targetRate;
  const newLength = Math.round(float32Array.length / ratio);
  const pcm16 = new Int16Array(newLength);

  for (let i = 0; i < newLength; i++) {
    const idx = Math.min(Math.round(i * ratio), float32Array.length - 1);
    const sample = Math.max(-1, Math.min(1, float32Array[idx]));
    pcm16[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return pcm16.buffer;
}

export default function Home() {
  const [isRecording, setIsRecording] = useState(false);
  const [liveTranscript, setLiveTranscript] = useState("");
  const [statusMessage, setStatusMessage] = useState("Ready to transcribe Hindi & English");

  const [transcriptions, setTranscriptions] = useState([]);
  const [editingId, setEditingId] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [editContent, setEditContent] = useState("");

  const [manualTitle, setManualTitle] = useState("");
  const [manualContent, setManualContent] = useState("");

  const wsRef = useRef(null);
  const audioContextRef = useRef(null);
  const workletNodeRef = useRef(null);
  const streamRef = useRef(null);

  const fetchTranscriptions = async () => {
    if (!API_URL) {
      throw new Error("NEXT_PUBLIC_API_URL is missing in .env.local");
    }
    const res = await fetch(`${API_URL}/api/transcriptions`);
    if (!res.ok) {
      throw new Error(`GET /api/transcriptions failed with status ${res.status}`);
    }
    const data = await res.json();
    setTranscriptions(data);
  };

  useEffect(() => {
    fetchTranscriptions().catch((err) => {
      console.error(err);
      setStatusMessage(`API Error: ${err.message}`);
    });
  }, []);

  const cleanupAudio = () => {
    if (workletNodeRef.current) {
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
  };

  const startRecording = async () => {
    if (!WS_URL) {
      setStatusMessage("Config Error: NEXT_PUBLIC_WS_URL is missing in .env.local");
      return;
    }

    try {
      setLiveTranscript("");
      setStatusMessage("Requesting microphone & connecting WebSocket...");

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const ws = new WebSocket(`${WS_URL}/ws/transcribe`);
      wsRef.current = ws;

      ws.onopen = async () => {
        try {
          const audioContext = new AudioContext();
          audioContextRef.current = audioContext;

          await audioContext.audioWorklet.addModule("/pcm-processor.js");

          const source = audioContext.createMediaStreamSource(stream);
          const workletNode = new AudioWorkletNode(audioContext, "pcm-processor");
          workletNodeRef.current = workletNode;

          workletNode.port.onmessage = (event) => {
            if (ws.readyState === WebSocket.OPEN) {
              const pcmBuffer = downsampleTo16kPCM(event.data, audioContext.sampleRate);
              ws.send(pcmBuffer);
            }
          };

          source.connect(workletNode);

          setIsRecording(true);
          setStatusMessage("Listening... Speak in Hindi, English, or Hinglish");
        } catch (audioErr) {
          console.error("AudioWorklet setup error:", audioErr);
          setStatusMessage(`Audio Error: ${audioErr.message}`);
          ws.close();
        }
      };

      ws.onmessage = (event) => {
        const payload = JSON.parse(event.data);
        if (payload.type === "transcript") {
          setLiveTranscript((prev) => prev + payload.text);
        } else if (payload.type === "saved") {
          setStatusMessage(`Saved to PostgreSQL (ID #${payload.id})`);
          fetchTranscriptions();
        } else if (payload.type === "empty") {
          setStatusMessage("No speech detected — nothing saved");
        } else if (payload.type === "error") {
          console.error("Backend WebSocket error:", payload.message);
          setStatusMessage(`Backend Error: ${payload.message}`);
        }
      };

      ws.onerror = (err) => {
        console.error("WebSocket connection error:", err);
        setStatusMessage("WebSocket error — check FastAPI terminal logs");
      };

      ws.onclose = (event) => {
        console.warn(`WebSocket closed: code=${event.code}, reason=${event.reason}`);
        cleanupAudio();
        setIsRecording(false);
        setStatusMessage((prev) =>
          prev.startsWith("Backend Error:") ||
          prev.startsWith("Audio Error:") ||
          prev.startsWith("Saved") ||
          prev.startsWith("No speech")
            ? prev
            : event.code === 1000
            ? "Ready to transcribe Hindi & English"
            : `Disconnected (Code ${event.code}${event.reason ? `: ${event.reason}` : ""})`
        );
      };
    } catch (err) {
      console.error("Start recording failed:", err);
      setStatusMessage(`Error: ${err.message}`);
      cleanupAudio();
    }
  };

  const stopRecording = () => {
    cleanupAudio();
    setIsRecording(false);

    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      setStatusMessage("Finalizing & saving transcript...");
      wsRef.current.send(JSON.stringify({ action: "stop" }));
    } else {
      setStatusMessage("Ready to transcribe Hindi & English");
    }
  };

  const handleManualCreate = async (e) => {
    e.preventDefault();
    if (!manualTitle.trim() || !manualContent.trim()) return;

    const res = await fetch(`${API_URL}/api/transcriptions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: manualTitle,
        content: manualContent,
        language: "Hindi / English",
      }),
    });

    if (!res.ok) {
      const errText = await res.text();
      setStatusMessage(`Create failed (${res.status}): ${errText}`);
      return;
    }

    setManualTitle("");
    setManualContent("");
    fetchTranscriptions();
  };

  const startEditing = (item) => {
    setEditingId(item.id);
    setEditTitle(item.title);
    setEditContent(item.content);
  };

  const handleUpdate = async (id) => {
    const res = await fetch(`${API_URL}/api/transcriptions/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: editTitle, content: editContent }),
    });

    if (!res.ok) {
      const errText = await res.text();
      setStatusMessage(`Update failed (${res.status}): ${errText}`);
      return;
    }

    setEditingId(null);
    fetchTranscriptions();
  };

  const handleDelete = async (id) => {
    const res = await fetch(`${API_URL}/api/transcriptions/${id}`, {
      method: "DELETE",
    });

    if (!res.ok) {
      const errText = await res.text();
      setStatusMessage(`Delete failed (${res.status}): ${errText}`);
      return;
    }

    fetchTranscriptions();
  };

  return (
    <main className="container">
      <header className="header">
        <h1>Real-Time Multilingual Speech-to-Text</h1>
        <p className="subtitle">Hindi • English • Hinglish | Next.js + FastAPI + Gemini Live API</p>
      </header>

      <section className="card">
        <div className="live-controls">
          {!isRecording ? (
            <button className="btn btn-primary" onClick={startRecording}>
              Start Live Recording
            </button>
          ) : (
            <button className="btn btn-danger" onClick={stopRecording}>
              Stop & Save Transcript
            </button>
          )}
          <span className={`status-badge ${isRecording ? "recording" : ""}`}>
            {statusMessage}
          </span>
        </div>

        <div className="transcript-box">
          {liveTranscript || (
            <span className="placeholder">
              Click "Start Live Recording" and speak in Hindi or English...
            </span>
          )}
        </div>
      </section>

      <section className="card">
        <h2>Add Manual Transcript Note</h2>
        <form onSubmit={handleManualCreate} className="manual-form">
          <input
            type="text"
            placeholder="Session Title (e.g., Client Meeting Notes)"
            value={manualTitle}
            onChange={(e) => setManualTitle(e.target.value)}
            required
          />
          <textarea
            rows="2"
            placeholder="Enter Hindi / English transcript text..."
            value={manualContent}
            onChange={(e) => setManualContent(e.target.value)}
            required
          />
          <button type="submit" className="btn btn-secondary">
            Save Note
          </button>
        </form>
      </section>

      <section className="card">
        <h2>Saved Transcriptions ({transcriptions.length})</h2>
        {transcriptions.length === 0 ? (
          <p className="placeholder">No transcriptions saved yet.</p>
        ) : (
          <div className="history-list">
            {transcriptions.map((item) => (
              <div key={item.id} className="history-item">
                {editingId === item.id ? (
                  <div className="edit-form">
                    <input
                      type="text"
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                    />
                    <textarea
                      rows="3"
                      value={editContent}
                      onChange={(e) => setEditContent(e.target.value)}
                    />
                    <div className="actions">
                      <button className="btn btn-primary" onClick={() => handleUpdate(item.id)}>
                        Save
                      </button>
                      <button className="btn btn-secondary" onClick={() => setEditingId(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="item-header">
                      <h3>{item.title}</h3>
                      {/* <span className="lang-tag">{item.language}</span> */}
                    </div>
                    <p className="item-content">{item.content}</p>
                    <div className="item-footer">
                      <small>{new Date(item.created_at).toLocaleString()}</small>
                      <div className="actions">
                        <button className="btn btn-small" onClick={() => startEditing(item)}>
                          Edit
                        </button>
                        <button
                          className="btn btn-small btn-danger"
                          onClick={() => handleDelete(item.id)}
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}