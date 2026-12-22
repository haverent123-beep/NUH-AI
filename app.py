
import os
import base64
import logging

from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
from google import genai
from google.genai import types

app = Flask(__name__)
CORS(app)
logging.basicConfig(level=logging.INFO)

# Maximum uploaded image size: 8 MB
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024


def get_gemini_client():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured in Render.")
    return genai.Client(api_key=api_key)


@app.route("/")
def home():
    try:
        return render_template("index.html")
    except Exception:
        return jsonify({"service": "NUH AI API", "status": "running"})


@app.route("/health")
def health():
    return jsonify({"service": "NUH AI API", "status": "running"})


# ---------------- CHAT API ----------------

@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()

    if not message:
        return jsonify({"error": "Please enter a question."}), 400

    if len(message) > 10000:
        return jsonify({"error": "Your message is too long."}), 400

    try:
        client = get_gemini_client()
        model = os.getenv(
            "GEMINI_CHAT_MODEL",
            "gemini-2.5-flash-lite"
        )

        response = client.models.generate_content(
            model=model,
            contents=message,
            config=types.GenerateContentConfig(
                system_instruction=(
                    "You are NUH AI, a helpful all-topic assistant. "
                    "Detect the user's language and reply in the same language "
                    "and writing system. If the user writes Telugu in Latin "
                    "letters, reply in natural Telugu transliteration. "
                    "If the user writes Telugu script, reply in Telugu script. "
                    "Reply in English when the user writes English. "
                    "Explain coding, science, education, technology and other "
                    "topics clearly. Never invent facts or references."
                ),
                max_output_tokens=2048,
            ),
        )

        answer = response.text or "No answer received."
        return jsonify({"reply": answer})

    except Exception as exc:
        app.logger.exception("NUH AI chat failed")
        return jsonify({
            "error": "Chat request failed. Check Gemini API key and model.",
            "details": str(exc)[:300]
        }), 502


# ---------------- IMAGE GENERATION ----------------

@app.route("/api/image", methods=["POST"])
def generate_image():

    uploaded = request.files.get("image")

    if uploaded:
        prompt = str(request.form.get("prompt", "")).strip()
    else:
        data = request.get_json(silent=True) or {}
        prompt = str(data.get("prompt", "")).strip()

    if not prompt:
        return jsonify({
            "error": "Please describe the image or editing instructions."
        }), 400

    if len(prompt) > 4000:
        return jsonify({
            "error": "Image prompt is too long (maximum 4000 characters)."
        }), 400

    try:
        client = get_gemini_client()

        # Gemini image generation model
        model = os.getenv(
            "GEMINI_IMAGE_MODEL",
            "gemini-3.1-flash-image"
        )

        # Prepare text-to-image request
        contents = prompt
        mode = "generate"

        # Reference image editing
        if uploaded:

            if uploaded.mimetype not in (
                "image/jpeg",
                "image/png",
                "image/webp"
            ):
                return jsonify({
                    "error": "Upload a PNG, JPG, or WebP image."
                }), 400

            image_bytes = uploaded.read(8 * 1024 * 1024 + 1)

            if not image_bytes:
                return jsonify({
                    "error": "Uploaded image is empty."
                }), 400

            if len(image_bytes) > 8 * 1024 * 1024:
                return jsonify({
                    "error": "Image is too large. Maximum 8 MB."
                }), 413

            image_part = types.Part.from_bytes(
                data=image_bytes,
                mime_type=uploaded.mimetype
            )

            contents = [image_part, prompt]
            mode = "edit"

        # Generate or edit using Gemini
        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"]
            )
        )

        # Extract generated image
        generated_image = None
        image_mime_type = "image/png"

        for candidate in (response.candidates or []):
            if not candidate.content:
                continue

            for part in (candidate.content.parts or []):
                if part.inline_data and part.inline_data.data:
                    generated_image = part.inline_data.data
                    image_mime_type = (
                        part.inline_data.mime_type or "image/png"
                    )
                    break

            if generated_image:
                break

        if not generated_image:
            return jsonify({
                "error": (
                    "Gemini did not return an image. "
                    "Try a different prompt or check model availability."
                ),
                "details": (response.text or "")[:300]
            }), 502

        encoded = base64.b64encode(
            generated_image
        ).decode("ascii")

        return jsonify({
            "image": f"data:{image_mime_type};base64,{encoded}",
            "mode": mode
        })

    except Exception as exc:
        app.logger.exception("NUH AI Gemini image request failed")

        error_text = str(exc)
        error_lower = error_text.lower()

        if "429" in error_text or "resource_exhausted" in error_lower:
            message = "Gemini image generation limit reached. Try again later."

        elif "403" in error_text or "permission_denied" in error_lower:
            message = "Gemini API permission denied. Check your API key and model access."

        elif "404" in error_text or "not_found" in error_lower:
            message = "Gemini image model not found or unavailable."

        elif "api_key" in error_lower or "api key" in error_lower:
            message = "Check your GEMINI_API_KEY in Render Environment."

        else:
            message = "Gemini image generation failed. Please try again."

        return jsonify({
            "error": message,
            "details": error_text[:300]
        }), 502


# ---------------- ERROR HANDLING ----------------

@app.errorhandler(413)
def file_too_large(error):
    return jsonify({
        "error": "Upload is too large. Maximum size is 8 MB."
    }), 413


# ---------------- START SERVER ----------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)
