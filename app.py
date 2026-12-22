
import os
import base64
import logging
import requests  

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

    # Get prompt from frontend
    data = request.get_json(silent=True) or {}
    prompt = str(data.get("prompt", "")).strip()

    if not prompt:
        return jsonify({"error": "Please enter an image prompt."}), 400

    if len(prompt) > 4000:
        return jsonify({"error": "Prompt is too long."}), 400

    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    api_token = os.getenv("CLOUDFLARE_API_TOKEN")

    if not account_id or not api_token:
        return jsonify({
            "error": "Cloudflare credentials are missing in Render."
        }), 503

    model = "@cf/black-forest-labs/flux-1-schnell"

    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/ai/run/{model}"
    )

    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json={"prompt": prompt},
            timeout=180
        )

        if not response.ok:
            app.logger.error(
                "Cloudflare error: %s",
                response.text[:500]
            )
            return jsonify({
                "error": "Cloudflare image generation failed.",
                "details": response.text[:300]
            }), 502

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        # Cloudflare may return image bytes directly
        if content_type.startswith("image/"):
            image_bytes = response.content
            mime_type = content_type.split(";")[0]

        else:
            # Also support a JSON/base64 image response
            result = response.json()

            if not result.get("success", True):
                raise RuntimeError(str(result.get("errors")))

            image_data = (
                result.get("result", {}).get("image")
            )

            if not image_data:
                raise RuntimeError(
                    "Cloudflare did not return image data."
                )

            image_bytes = base64.b64decode(image_data)
            mime_type = "image/jpeg"

        encoded = base64.b64encode(
            image_bytes
        ).decode("ascii")

        return jsonify({
            "image": f"data:{mime_type};base64,{encoded}",
            "mode": "generate"
        })

    except Exception as exc:
        app.logger.exception("Cloudflare image generation failed")

        return jsonify({
            "error": "Image generation failed. Please try again.",
            "details": str(exc)[:300]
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
