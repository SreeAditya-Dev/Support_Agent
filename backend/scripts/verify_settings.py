from app.core.config import get_settings

s = get_settings()
print("env_file_ok   =", bool(s.gemini_api_key and s.nvidia_api_key and s.anthropic_api_key))
print("gemini_keylen =", len(s.gemini_api_key))
print("nvidia_keylen =", len(s.nvidia_api_key))
print("anthro_keylen =", len(s.anthropic_api_key))
print("decision      =", s.gemini_decision_model, "|", s.decision_provider)
print("embedding     =", s.nvidia_embed_model, "|", s.embedding_provider)
print("generation    =", s.anthropic_model, "|", s.generation_provider)
print("dims          =", s.embedding_dimensions)
print("web_origin    =", s.web_origin)
