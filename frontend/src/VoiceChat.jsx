import React, { useState, useEffect, useRef } from 'react';
import './VoiceChat.css';

const VoiceChat = () => {
    const [isRecording, setIsRecording] = useState(false);
    const [messages, setMessages] = useState([]);
    const [status, setStatus] = useState('Disconnected');
    const [partialTranscript, setPartialTranscript] = useState('');

    const socketRef = useRef(null);
    const audioContextRef = useRef(null);
    const processorRef = useRef(null);
    const mediaStreamRef = useRef(null);

    useEffect(() => {
        connectWebSocket();
        return () => {
            if (socketRef.current) {
                try { socketRef.current.close(); } catch (e) { }
            }
            stopRecording();
        };
    }, []);

    const connectWebSocket = () => {
        socketRef.current = new WebSocket('ws://localhost:8004/ws');

        socketRef.current.onopen = () => {
            setStatus('Connected');
            console.log('WebSocket Connected');
        };

        socketRef.current.onclose = () => {
            setStatus('Disconnected');
            console.log('WebSocket Disconnected');
        };

        socketRef.current.onerror = (error) => {
            console.error('WebSocket Error:', error);
            setStatus('Error');
        };

        socketRef.current.onmessage = (event) => {
            const data = JSON.parse(event.data);
            handleServerMessage(data);
        };
    };

    // Audio Playback
    const [audioQueue, setAudioQueue] = useState([]);
    const [isPlaying, setIsPlaying] = useState(false);
    const speakerContextRef = useRef(null);
    const nextStartTimeRef = useRef(0);

    useEffect(() => {
        // Initialize Speaker Context
        speakerContextRef.current = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
        nextStartTimeRef.current = speakerContextRef.current.currentTime;
        return () => {
            if (speakerContextRef.current) speakerContextRef.current.close();
        };
    }, []);

    const playNextChunk = async (base64Data) => {
        try {
            const binaryString = window.atob(base64Data);
            const len = binaryString.length;
            const bytes = new Uint8Array(len);
            for (let i = 0; i < len; i++) {
                bytes[i] = binaryString.charCodeAt(i);
            }
            // PCM 16-bit LE, 24kHz, Mono
            const float32 = new Float32Array(len / 2);
            const view = new DataView(bytes.buffer);
            for (let i = 0; i < len / 2; i++) {
                const int16 = view.getInt16(i * 2, true); // little-endian
                float32[i] = int16 / 32768.0;
            }

            const buffer = speakerContextRef.current.createBuffer(1, float32.length, 24000);
            buffer.getChannelData(0).set(float32);

            const source = speakerContextRef.current.createBufferSource();
            source.buffer = buffer;
            source.connect(speakerContextRef.current.destination);

            // Scheduling
            const currentTime = speakerContextRef.current.currentTime;
            if (nextStartTimeRef.current < currentTime) {
                nextStartTimeRef.current = currentTime;
            }
            source.start(nextStartTimeRef.current);
            nextStartTimeRef.current += buffer.duration;

        } catch (e) {
            console.error("Audio Decode Error:", e);
        }
    };

    const stopAudio = () => {
        if (speakerContextRef.current) {
            speakerContextRef.current.close().then(() => {
                speakerContextRef.current = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
                nextStartTimeRef.current = speakerContextRef.current.currentTime;
            });
        }
        setAudioQueue([]);
        setIsPlaying(false);
    };

    const handleServerMessage = (data) => {
        if (data.type === 'user') {
            setMessages(prev => [...prev, { role: 'user', text: data.text }]);
        } else if (data.type === 'agent_partial') {
            setPartialTranscript(prev => prev + data.text);
        } else if (data.type === 'agent_final') {
            setMessages(prev => [...prev, { role: 'agent', text: data.text }]);
            setPartialTranscript('');
        } else if (data.type === 'audio') {
            playNextChunk(data.data);
        } else if (data.type === 'interrupt') {
            console.log("Interrupted!");
            stopAudio();
            setPartialTranscript('');
        } else if (data.type === 'error') {
            console.error("Backend Error:", data.text);
        }
    };

    // --- Visualizer Logic ---
    const canvasRef = useRef(null);
    const analyzerRef = useRef(null);
    const animationFrameRef = useRef(null);

    const startVisualizer = () => {
        if (!audioContextRef.current || !canvasRef.current) return;

        analyzerRef.current = audioContextRef.current.createAnalyser();
        analyzerRef.current.fftSize = 256;
        const source = audioContextRef.current.createMediaStreamSource(mediaStreamRef.current);
        source.connect(analyzerRef.current);

        const canvas = canvasRef.current;
        const ctx = canvas.getContext('2d');
        const bufferLength = analyzerRef.current.frequencyBinCount;
        const dataArray = new Uint8Array(bufferLength);

        const draw = () => {
            if (!isRecording) return;

            animationFrameRef.current = requestAnimationFrame(draw);

            analyzerRef.current.getByteFrequencyData(dataArray);

            // Calculate average volume
            let sum = 0;
            for (let i = 0; i < bufferLength; i++) {
                sum += dataArray[i];
            }
            const average = sum / bufferLength;
            const volume = Math.min(1, average / 50);

            // Clear canvas
            ctx.clearRect(0, 0, canvas.width, canvas.height);

            // Draw "Siri-like" Wave (Simplified)
            const centerX = canvas.width / 2;
            const centerY = canvas.height / 2;

            const colors = ['rgba(255, 82, 82, 0.8)', 'rgba(97, 218, 251, 0.8)', 'rgba(255, 255, 255, 0.8)'];

            for (let i = 0; i < 3; i++) {
                ctx.beginPath();
                ctx.strokeStyle = colors[i];
                ctx.lineWidth = 2 + volume * 5;

                const time = Date.now() / 200 + i * 100;
                const amplitude = 20 + volume * 100;
                const frequency = 0.02;

                for (let x = 0; x < canvas.width; x++) {
                    const y = centerY + Math.sin(x * frequency + time) * amplitude * Math.sin(x / canvas.width * Math.PI); // Window function
                    if (x === 0) ctx.moveTo(x, y);
                    else ctx.lineTo(x, y);
                }
                ctx.stroke();
            }
        };
        draw();
    };

    const startRecording = async () => {
        try {
            setIsRecording(true);

            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            mediaStreamRef.current = stream;

            audioContextRef.current = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
            const source = audioContextRef.current.createMediaStreamSource(stream);
            processorRef.current = audioContextRef.current.createScriptProcessor(4096, 1, 1);
            source.connect(processorRef.current);
            processorRef.current.connect(audioContextRef.current.destination);

            processorRef.current.onaudioprocess = (e) => {
                const inputData = e.inputBuffer.getChannelData(0);
                const buffer = new ArrayBuffer(inputData.length * 2);
                const view = new DataView(buffer);
                for (let i = 0; i < inputData.length; i++) {
                    let s = Math.max(-1, Math.min(1, inputData[i]));
                    view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
                }
                if (socketRef.current && socketRef.current.readyState === WebSocket.OPEN) {
                    socketRef.current.send(buffer);
                }
            };

            // Start Visualizer
            analyzerRef.current = audioContextRef.current.createAnalyser();
            analyzerRef.current.fftSize = 256;
            const visSource = audioContextRef.current.createMediaStreamSource(stream);
            visSource.connect(analyzerRef.current);

            if (animationFrameRef.current) cancelAnimationFrame(animationFrameRef.current);

            // Animation Loop
            const canvas = canvasRef.current;
            if (canvas) {
                const ctx = canvas.getContext('2d');
                const bufferLength = analyzerRef.current.frequencyBinCount;
                const dataArray = new Uint8Array(bufferLength);

                const render = () => {
                    animationFrameRef.current = requestAnimationFrame(render);
                    analyzerRef.current.getByteFrequencyData(dataArray);

                    let sum = 0;
                    for (let i = 0; i < bufferLength; i++) { sum += dataArray[i]; }
                    const average = sum / bufferLength;
                    const volume = Math.max(0.1, Math.min(1.5, average / 30));

                    ctx.clearRect(0, 0, canvas.width, canvas.height);
                    const centerX = canvas.width / 2;
                    const centerY = canvas.height / 2;
                    const colors = ['rgba(97, 218, 251, 0.6)', 'rgba(255, 82, 82, 0.6)', 'rgba(255, 255, 255, 0.4)'];

                    colors.forEach((color, i) => {
                        ctx.beginPath();
                        ctx.strokeStyle = color;
                        ctx.lineWidth = 3;
                        const t = Date.now() / 300 + i;

                        for (let x = 0; x < canvas.width; x++) {
                            const y = centerY + Math.sin(x * 0.02 + t) * (volume * 50) * Math.sin((x / canvas.width) * Math.PI);
                            if (x === 0) ctx.moveTo(x, y);
                            else ctx.lineTo(x, y);
                        }
                        ctx.stroke();
                    });
                };
                render();
            }

        } catch (err) {
            console.error('Error accessing microphone:', err);
            setIsRecording(false);
        }
    };

    const stopRecording = () => {
        setIsRecording(false);
        if (animationFrameRef.current) cancelAnimationFrame(animationFrameRef.current);
        if (canvasRef.current) {
            const ctx = canvasRef.current.getContext('2d');
            ctx.clearRect(0, 0, canvasRef.current.width, canvasRef.current.height);
        }

        if (processorRef.current) {
            processorRef.current.disconnect();
            processorRef.current = null;
        }
        if (audioContextRef.current) {
            audioContextRef.current.close();
            audioContextRef.current = null;
        }
        if (mediaStreamRef.current) {
            mediaStreamRef.current.getTracks().forEach(track => track.stop());
            mediaStreamRef.current = null;
        }
    };

    const toggleRecording = () => {
        if (isRecording) {
            stopRecording();
        } else {
            startRecording();
        }
    };

    const messagesEndRef = useRef(null);
    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    };
    useEffect(() => {
        scrollToBottom();
    }, [messages, partialTranscript]);

    return (
        <div className="main-app-container">
            {/* Branding Header */}
            <header className="branding-header">
                <div className="logo-section">
                    <img src="/src/assets/murf_logo.png" alt="Murf AI Logo" className="murf-logo" />
                </div>
                <div className="header-info">
                    <h1 className="tagline">Built using Murf Falcon – the consistently fastest TTS API.</h1>
                    <div className="team-id">TEAM ID: Murf-250545</div>
                </div>
            </header>

            {/* Main Content Area */}
            <div className="split-layout-container">
                {/* Left Panel: Visuals & Controls */}
                <div className="left-panel">
                    <div className={`status-badge ${status.toLowerCase()}`}>
                        <span className="status-dot"></span> {status}
                    </div>

                    <div className="visualizer-container">
                        <canvas
                            ref={canvasRef}
                            width="400"
                            height="300"
                            className={`audio-canvas ${isRecording ? 'active' : ''}`}
                        />

                        <div className={`ai-orb ${isRecording ? 'pulsing' : ''}`}>
                            <div className="orb-core"></div>
                            <div className="orb-glow"></div>
                        </div>
                    </div>

                    <div className="control-bar">
                        <button
                            className={`mic-toggle-btn ${isRecording ? 'active' : ''}`}
                            onClick={toggleRecording}
                            title={isRecording ? "Stop Listening" : "Start Listening"}
                        >
                            {isRecording ? (
                                <svg viewBox="0 0 24 24" width="32" height="32" fill="white"><path d="M6 6h12v12H6z" /></svg>
                            ) : (
                                <svg viewBox="0 0 24 24" width="32" height="32" fill="white"><path d="M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 1.66 9 5v6c0 1.66 1.34 3 3 3z" /><path d="M17 11c0 2.76-2.24 5-5 5s-5-2.24-5-5H5c0 3.53 2.61 6.43 6 6.92V21h2v-3.08c3.39-.49 6-3.39 6-6.92h-2z" /></svg>
                            )}
                        </button>
                        <div className="instruction-text">
                            {isRecording ? "Listening..." : "Tap to Speak"}
                        </div>
                    </div>
                </div>

                {/* Right Panel: Chat Transcript */}
                <div className="right-panel">
                    <div className="chat-header">
                        <h2>Conversation</h2>
                    </div>
                    <div className="transcript-scroll-area">
                        {messages.length === 0 && !partialTranscript && (
                            <div className="empty-state">
                                <p>Say "Hello" or ask "What time is it?" to start.</p>
                            </div>
                        )}
                        {messages.map((msg, index) => (
                            <div key={index} className={`chat-bubble ${msg.role}`}>
                                <div className="bubble-content">{msg.text}</div>
                            </div>
                        ))}
                        {partialTranscript && (
                            <div className="chat-bubble agent processing">
                                <div className="bubble-content">
                                    <span className="typing-indicator">Recall: </span>
                                    {partialTranscript}
                                </div>
                            </div>
                        )}
                        <div ref={messagesEndRef} />
                    </div>
                </div>
            </div>
        </div>
    );
};

export default VoiceChat;
