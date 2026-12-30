"""
Vision Agent – Image Understanding & OCR.

Extracts text from images using PaddleOCR (primary) or pytesseract (fallback),
then uses the LLM to answer questions about the image content.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path

from app.agents.state import AgentState
from app.agents.tools import extract_image_text
from app.services.llm_service import ollama_service

logger = logging.getLogger(__name__)

_VISION_PROMPT = """\
You are a vision assistant helping a user understand an image.

Image metadata:
- File: {path}
- Dimensions: {width} × {height} pixels
- Color mode: {mode}

Extracted text from the image (via OCR):
---
{text}
---

User question: {question}

Based on the extracted text and image metadata, provide a helpful answer. \
If OCR was unable to extract text, explain what might be in the image based on the metadata.

Answer:"""

# Common image extensions
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif", ".gif", ".webp"}


async def vision_agent_node(state: AgentState) -> AgentState:
    """
    Vision agent node: extract text from image → answer question about it.
    """
    query = state["user_query"]
    file_paths = state.get("file_paths", [])
    logger.info(f"[Vision Agent] Processing: {query[:80]!r}")

    step = {
        "agent": "vision_agent",
        "action": "image_ocr",
        "result": "",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    # Handle direct base64 image uploads from frontend
    images = state.get("images", [])
    if images:
        try:
            step["result"] = f"Processing {len(images)} uploaded image(s) via multimodal LLM."
            
            prompt = f"You are a vision assistant. Analyze the provided image(s) and answer the following question: {query}"
            
            # Pass images directly to ollama
            llm_result = await ollama_service.generate(
                prompt=prompt, 
                temperature=0.4,
                images=images
            )
            answer = llm_result["response"]
            
            return {
                **state,
                "final_answer": answer,
                "active_agent": "vision_agent",
                "agent_steps": state.get("agent_steps", []) + [step],
            }
        except Exception as e:
            logger.error(f"[Vision Agent] Multimodal error: {e}", exc_info=True)
            answer = f"Vision processing failed: {e}"
            step["result"] = f"Error: {e}"
            
            return {
                **state,
                "final_answer": answer,
                "active_agent": "vision_agent",
                "agent_steps": state.get("agent_steps", []) + [step],
            }

    # Find an image file strictly from the files provided for this request
    image_file = None
    for fp in file_paths:
        if any(fp.lower().endswith(ext) for ext in _IMAGE_EXTENSIONS):
            image_file = fp
            break

    if not image_file:
        answer = (
            "No image file was found. Please upload an image (PNG, JPG, etc.) "
            "and then ask your question about it."
        )
        step["result"] = "No image file found."
        return {
            **state,
            "final_answer": answer,
            "active_agent": "vision_agent",
            "agent_steps": state.get("agent_steps", []) + [step],
        }

    try:
        # 1. Extract text via OCR (owner/role-isolated)
        from app.config import get_settings
        meta = state.get("metadata") or {}
        ocr_result = await extract_image_text(
            image_file,
            workspace_dir=get_settings().WORKSPACE_DIR,
            user_id=meta.get("user_id"),
            user_role=meta.get("user_role", "employee"),
        )

        if not ocr_result.get("success"):
            raise RuntimeError(ocr_result.get("error", "OCR failed"))

        step["result"] = (
            f"Processed image {Path(image_file).name} "
            f"({ocr_result['width']}×{ocr_result['height']}px) | "
            f"OCR: {'yes' if ocr_result.get('ocr_used') else 'unavailable'} | "
            f"Text chars: {len(ocr_result.get('text', ''))}"
        )

        # 2. Generate answer (spotlight untrusted OCR text against visual prompt injection)
        from app.security.guardrails import guardrails
        ocr_text = ocr_result.get("text", "(no text extracted)") or "(no text extracted)"
        wrapped_ocr, sec_rule = guardrails.spotlight_context([ocr_text[:4000]])
        prompt = _VISION_PROMPT.format(
            path=Path(image_file).name,
            width=ocr_result["width"],
            height=ocr_result["height"],
            mode=ocr_result["mode"],
            text=f"{sec_rule}\n{wrapped_ocr}",
            question=query,
        )
        llm_result = await ollama_service.generate(prompt=prompt, temperature=0.4)
        answer = llm_result["response"]

    except Exception as e:
        logger.error(f"[Vision Agent] Error: {e}", exc_info=True)
        answer = f"Vision processing failed: {e}"
        step["result"] = f"Error: {e}"

    return {
        **state,
        "final_answer": answer,
        "active_agent": "vision_agent",
        "agent_steps": state.get("agent_steps", []) + [step],
    }
