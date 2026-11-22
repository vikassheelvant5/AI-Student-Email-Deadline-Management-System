import json

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

from app.models import ChatMessage, ChatSession, Email, Task, db
from app.services.ai_nlp_service import ai_engine

chat_bp = Blueprint("chat", __name__)


@chat_bp.route("/")
@login_required
def index():
    # Fetch or create default session
    session = (
        ChatSession.query.filter_by(user_id=current_user.id)
        .order_by(ChatSession.updated_at.desc())
        .first()
    )
    if not session:
        session = ChatSession(user_id=current_user.id, title="Main Discussion")
        db.session.add(session)
        db.session.commit()

    messages = session.messages.order_by(ChatMessage.created_at.asc()).all()

    return render_template("chat/index.html", session=session, messages=messages)


@chat_bp.route("/send", methods=["POST"])
@login_required
def send_message():
    data = request.get_json() or {}
    user_query = data.get("message", "").strip()
    session_id = data.get("session_id")

    if not user_query:
        return jsonify({"error": "Message cannot be empty"}), 400

    session = None
    if session_id:
        session = ChatSession.query.filter_by(
            id=session_id, user_id=current_user.id
        ).first()

    if not session:
        session = ChatSession(user_id=current_user.id, title=user_query[:35] + "...")
        db.session.add(session)
        db.session.commit()

    # Save user message
    user_msg = ChatMessage(session_id=session.id, sender="user", message=user_query)
    db.session.add(user_msg)
    db.session.commit()

    # Query RAG Engine strictly with current user's emails and tasks
    user_emails = Email.query.filter_by(user_id=current_user.id).all()
    user_tasks = Task.query.filter_by(user_id=current_user.id).all()

    rag_response = ai_engine.answer_email_query(
        query=user_query, user_emails=user_emails, user_tasks=user_tasks
    )

    # Save assistant response
    assistant_msg = ChatMessage(
        session_id=session.id,
        sender="assistant",
        message=rag_response["answer"],
        sources=json.dumps(rag_response.get("sources", [])),
    )
    db.session.add(assistant_msg)
    db.session.commit()

    return jsonify(
        {
            "status": "success",
            "reply": rag_response["answer"],
            "sources": rag_response.get("sources", []),
            "session_id": session.id,
        }
    )


@chat_bp.route("/clear", methods=["POST"])
@login_required
def clear_chat():
    sessions = ChatSession.query.filter_by(user_id=current_user.id).all()
    for s in sessions:
        db.session.delete(s)

    new_session = ChatSession(user_id=current_user.id, title="New Discussion")
    db.session.add(new_session)
    db.session.commit()

    return jsonify({"status": "success", "session_id": new_session.id})
