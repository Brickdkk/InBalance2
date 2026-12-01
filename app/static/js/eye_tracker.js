/**
 * InBalance - Eye & Attention Tracker (MediaPipe FaceLandmarker)
 * Se ejecuta 100% localmente en el navegador del estudiante.
 * Verifica presencia facial, orientación de la cabeza y dirección de la mirada hacia la pantalla.
 */

const MEDIAPIPE_VISION_URL = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/vision_bundle.mjs";
const MEDIAPIPE_WASM_URL = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm";
const FACE_LANDMARKER_MODEL_URL =
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

// Umbrales calibrados para uso frente a laptop/PC
const THRESHOLDS = {
    maxYawDeg: 26,          // Giro lateral máximo de cabeza (grados)
    maxPitchUpDeg: 22,      // Cabeza hacia arriba (grados)
    maxPitchDownDeg: 24,    // Cabeza hacia abajo / celular (grados)
    maxEyeLookH: 0.58,      // Blendshape eyeLookIn / eyeLookOut
    maxEyeLookUp: 0.58,     // Blendshape eyeLookUp
    maxEyeLookDown: 0.62,   // Blendshape eyeLookDown
    blinkClosed: 0.68,      // Blendshape eyeBlink (ojos cerrados)
    distractionGraceMs: 2500, // Tiempo continuo distraído antes de pausar el timer
    recoveryGraceMs: 500,     // Tiempo continuo mirando antes de reanudar
    sampleIntervalMs: 150,    // ~6-7 FPS para bajo consumo de CPU/batería
};

class EyeTracker {
    constructor() {
        this.faceLandmarker = null;
        this.loadingPromise = null;
        this.stream = null;
        this.videoEl = null;
        this.rafId = null;
        this.running = false;
        this.lastSampleTime = 0;

        this.isFocused = true;
        this.distractedSince = null;
        this.focusedSince = null;
        this.lastStatusCode = "idle";

        this.onStatusChange = null;
        this.onFocusChange = null;
    }

    async _ensureModelLoaded() {
        if (this.faceLandmarker) return this.faceLandmarker;
        if (this.loadingPromise) return this.loadingPromise;

        this.loadingPromise = (async () => {
            const vision = await import(MEDIAPIPE_VISION_URL);
            const { FilesetResolver, FaceLandmarker } = vision;
            const filesetResolver = await FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_URL);

            const baseOptions = {
                modelAssetPath: FACE_LANDMARKER_MODEL_URL,
                delegate: "GPU",
            };

            const config = {
                baseOptions,
                runningMode: "VIDEO",
                numFaces: 1,
                outputFaceBlendshapes: true,
                outputFacialTransformationMatrixes: true,
                minFaceDetectionConfidence: 0.5,
                minFacePresenceConfidence: 0.5,
                minTrackingConfidence: 0.5,
            };

            try {
                this.faceLandmarker = await FaceLandmarker.createFromOptions(filesetResolver, config);
            } catch (_gpuErr) {
                // Fallback a CPU si WebGL/GPU no está disponible
                config.baseOptions = { modelAssetPath: FACE_LANDMARKER_MODEL_URL, delegate: "CPU" };
                this.faceLandmarker = await FaceLandmarker.createFromOptions(filesetResolver, config);
            }
            return this.faceLandmarker;
        })();

        try {
            return await this.loadingPromise;
        } catch (err) {
            this.loadingPromise = null;
            throw err;
        }
    }

    async start({ videoEl, onStatusChange, onFocusChange }) {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            throw new Error("Tu navegador no soporta acceso a la cámara (requiere HTTPS o localhost).");
        }

        this.stop();
        this.videoEl = videoEl;
        this.onStatusChange = onStatusChange || null;
        this.onFocusChange = onFocusChange || null;

        this._emitStatus("requesting", "Solicitando permiso de cámara...");

        try {
            this.stream = await navigator.mediaDevices.getUserMedia({
                video: {
                    facingMode: "user",
                    width: { ideal: 640 },
                    height: { ideal: 480 },
                },
                audio: false,
            });
        } catch (err) {
            this._emitStatus("denied", "Permiso de cámara denegado");
            if (err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")) {
                throw new Error("Debes permitir el acceso a la cámara para activar el modo enfoque.");
            }
            if (err && err.name === "NotFoundError") {
                throw new Error("No se encontró ninguna cámara conectada en este equipo.");
            }
            throw new Error("No se pudo acceder a la cámara. Revisa que no esté siendo usada por otra aplicación.");
        }

        this.videoEl.srcObject = this.stream;
        this.videoEl.muted = true;
        this.videoEl.playsInline = true;
        await this.videoEl.play();

        this._emitStatus("loading", "Cargando detector ocular...");
        try {
            await this._ensureModelLoaded();
        } catch (err) {
            this.stop();
            throw new Error("No se pudo cargar el detector de mirada. Verifica tu conexión a internet.");
        }

        this.running = true;
        this.isFocused = true;
        this.distractedSince = null;
        this.focusedSince = performance.now();
        this.lastSampleTime = 0;

        this._emitStatus("focused", "Ojos en la pantalla");
        this._loop();
    }

    stop() {
        this.running = false;
        if (this.rafId !== null) {
            cancelAnimationFrame(this.rafId);
            this.rafId = null;
        }
        if (this.stream) {
            this.stream.getTracks().forEach((track) => track.stop());
            this.stream = null;
        }
        if (this.videoEl) {
            this.videoEl.pause();
            this.videoEl.srcObject = null;
        }
        this.distractedSince = null;
        this.focusedSince = null;
        this.isFocused = true;
        this.lastStatusCode = "idle";
    }

    _emitStatus(code, message) {
        if (code === this.lastStatusCode && code !== "distracted") return;
        this.lastStatusCode = code;
        if (this.onStatusChange) {
            this.onStatusChange({ code, message });
        }
    }

    _extractHeadPoseDegrees(matrixData) {
        // matrixData es una matriz 4x4 column-major de MediaPipe
        // R = [m0 m4 m8; m1 m5 m9; m2 m6 m10]
        const r00 = matrixData[0];
        const r10 = matrixData[1];
        const r20 = matrixData[2];
        const r21 = matrixData[6];
        const r22 = matrixData[10];

        const sy = Math.sqrt(r00 * r00 + r10 * r10);
        let pitchRad, yawRad;
        if (sy > 1e-6) {
            pitchRad = Math.atan2(r21, r22);
            yawRad = Math.atan2(-r20, sy);
        } else {
            pitchRad = Math.atan2(-matrixData[9], matrixData[5]);
            yawRad = Math.atan2(-r20, sy);
        }

        const radToDeg = 180 / Math.PI;
        return {
            yaw: yawRad * radToDeg,
            pitch: pitchRad * radToDeg,
        };
    }

    _evaluateAttention(result) {
        const hasFace = result.faceLandmarks && result.faceLandmarks.length > 0;
        if (!hasFace) {
            return { looking: false, reason: "No se detecta tu rostro frente a la cámara" };
        }

        // 1. Verificar orientación de la cabeza (matriz de transformación facial)
        if (result.facialTransformationMatrixes && result.facialTransformationMatrixes.length > 0) {
            const mat = result.facialTransformationMatrixes[0].data;
            if (mat && mat.length >= 16) {
                const { yaw, pitch } = this._extractHeadPoseDegrees(mat);
                if (Math.abs(yaw) > THRESHOLDS.maxYawDeg) {
                    return { looking: false, reason: "Cabeza girada fuera de la pantalla" };
                }
                if (pitch > THRESHOLDS.maxPitchUpDeg || pitch < -THRESHOLDS.maxPitchDownDeg) {
                    return { looking: false, reason: "Mirada fuera del ángulo de la pantalla" };
                }
            }
        }

        // 2. Verificar ojos abiertos y dirección de la mirada usando blendshapes
        if (result.faceBlendshapes && result.faceBlendshapes.length > 0) {
            const cats = result.faceBlendshapes[0].categories || [];
            const scores = {};
            for (const c of cats) {
                scores[c.categoryName] = c.score;
            }

            const blinkL = scores.eyeBlinkLeft || 0;
            const blinkR = scores.eyeBlinkRight || 0;
            if (blinkL > THRESHOLDS.blinkClosed && blinkR > THRESHOLDS.blinkClosed) {
                return { looking: false, reason: "Ojos cerrados" };
            }

            const lookLeft = Math.max(scores.eyeLookOutLeft || 0, scores.eyeLookInRight || 0);
            const lookRight = Math.max(scores.eyeLookInLeft || 0, scores.eyeLookOutRight || 0);
            const lookUp = Math.max(scores.eyeLookUpLeft || 0, scores.eyeLookUpRight || 0);
            const lookDown = Math.max(scores.eyeLookDownLeft || 0, scores.eyeLookDownRight || 0);

            if (lookLeft > THRESHOLDS.maxEyeLookH || lookRight > THRESHOLDS.maxEyeLookH) {
                return { looking: false, reason: "Desviaste la mirada hacia un lado" };
            }
            if (lookUp > THRESHOLDS.maxEyeLookUp) {
                return { looking: false, reason: "Mirando hacia arriba" };
            }
            if (lookDown > THRESHOLDS.maxEyeLookDown) {
                return { looking: false, reason: "Mirando hacia abajo" };
            }
        }

        return { looking: true, reason: "Ojos en la pantalla" };
    }

    _loop() {
        if (!this.running) return;

        const now = performance.now();
        if (
            this.videoEl &&
            this.videoEl.readyState >= 2 &&
            this.faceLandmarker &&
            now - this.lastSampleTime >= THRESHOLDS.sampleIntervalMs
        ) {
            this.lastSampleTime = now;
            try {
                const result = this.faceLandmarker.detectForVideo(this.videoEl, now);
                const evaluation = this._evaluateAttention(result);

                if (evaluation.looking) {
                    this.distractedSince = null;
                    if (!this.isFocused) {
                        if (!this.focusedSince) this.focusedSince = now;
                        if (now - this.focusedSince >= THRESHOLDS.recoveryGraceMs) {
                            this.isFocused = true;
                            this._emitStatus("focused", "Ojos en la pantalla");
                            if (this.onFocusChange) this.onFocusChange(true, evaluation.reason);
                        }
                    } else {
                        this._emitStatus("focused", "Ojos en la pantalla");
                    }
                } else {
                    this.focusedSince = null;
                    if (!this.distractedSince) this.distractedSince = now;
                    const elapsed = now - this.distractedSince;

                    if (elapsed >= THRESHOLDS.distractionGraceMs) {
                        if (this.isFocused) {
                            this.isFocused = false;
                            if (this.onFocusChange) this.onFocusChange(false, evaluation.reason);
                        }
                        this._emitStatus("distracted", evaluation.reason);
                    } else if (elapsed >= 600 && this.isFocused) {
                        this._emitStatus("warning", "Verificando mirada...");
                    }
                }
            } catch (_err) {
                // Ignorar frames transitorios durante cambios de resolución
            }
        }

        this.rafId = requestAnimationFrame(() => this._loop());
    }
}

window.InBalanceEyeTracker = new EyeTracker();
