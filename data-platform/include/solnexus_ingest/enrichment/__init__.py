"""LLM conversation enrichment (FR-13, docs/contracts/conversation-enrichment-v1.md).

Each lead conversation thread is summarised into a provider-neutral ConversationInsight and stored append-only in
enrichment.conversation_extractions. Insights are suggestions: nothing here ever writes staff-owned `app` data
(architecture decision 11). The provider sits behind ConversationExtractor, so Gemini now and Claude later differ only
by adapter and setting.
"""
