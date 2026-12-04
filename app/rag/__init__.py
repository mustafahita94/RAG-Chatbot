"""Retrieval and grounded generation.

Phase 3 retrieval:
  python -m app.rag.retrieve --examples
  python eval/verify_embeddings.py

Phase 5 ask (generation + validator):
  python -m app.ask --exit-gates
  python -m app.ask "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?"
"""
