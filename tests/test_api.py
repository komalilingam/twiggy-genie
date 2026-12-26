import os
os.environ["DB_PATH"] = ":memory:"

from app import core
from app.main import Profile, Signup, Login, app, eval_token, login, signup, health, mcp
import jwt, time
import pytest

def test_eval_token_returns_only_valid_bearer_token_for_all_diets():
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        result = eval_token(Profile(diet=diet, allergens=["peanuts"], city="Bengaluru", budget=500))
        assert list(result) == ["token"]
        assert core.user(result["token"])[1]["diet"] == diet

def test_eval_token_rejects_invalid_profile():
    try:
        eval_token(Profile(diet="veg", allergens=[], city="Jaipur", budget=500))
        assert False, "Unsupported city must be rejected"
    except core.Refused as e:
        assert "city" in str(e)

def test_signup_schema_rejects_short_password_and_bad_email():
    from pydantic import ValidationError
    profile = Profile(diet="veg", allergens=[], city="Bengaluru", budget=500)
    with pytest.raises(ValidationError) as short_password:
        Signup(email="person@example.com", password="short", profile=profile)
    assert any(error["loc"] == ("password",) and error["type"] == "string_too_short" for error in short_password.value.errors())
    with pytest.raises(ValidationError) as bad_email:
        Signup(email="not-an-email", password="long-enough-password", profile=profile)
    assert any(error["loc"] == ("email",) for error in bad_email.value.errors())

def test_signup_password_hash_and_jwt_login_cycle():
    email = "journey@example.test"
    profile = Profile(name="Journey Tester", diet="veg", allergens=["peanuts"], city="Bengaluru", budget=650)
    token = signup(Signup(email=email, password="secure-password-123", profile=profile))["token"]
    claims = jwt.decode(token, core.JWT_SECRET, algorithms=["HS256"])
    assert int(claims["exp"]) > int(time.time())
    assert core.user(token)[1]["name"] == "Journey Tester"
    stored = core.q("select pw from users where email=?", email)[0]["pw"]
    assert stored and stored != "secure-password-123" and "$" in stored
    assert login(Login(email=email, password="secure-password-123"))["token"] == token
    try:
        login(Login(email=email, password="incorrect-password"))
        assert False, "Invalid password must be rejected"
    except Exception as e:
        assert getattr(e, "status_code", None) == 401

def test_expired_jwt_is_rejected():
    token = jwt.encode({"sub": "1", "iat": 1, "exp": 2, "jti": "expired"}, core.JWT_SECRET, algorithm="HS256")
    try:
        core.user(token)
        assert False, "Expired JWT must be rejected"
    except core.Refused as e:
        assert "expired" in str(e)

def test_agent_error_classification_does_not_echo_credentials_or_prompt():
    from app import agent
    category, message = agent.safe_error(RuntimeError("GROQ_API_KEY is not configured"))
    assert category == "configuration"
    assert "GROQ_API_KEY" in message
    assert "secret" not in message.lower()

def test_agent_classifies_provider_statuses_and_timeouts():
    import httpx
    from app import agent
    def status_error(status, payload):
        response = httpx.Response(status, json=payload, request=httpx.Request("POST", agent.URL))
        try: response.raise_for_status()
        except httpx.HTTPStatusError as exc: return agent.safe_error(exc)
    assert status_error(401, {"error": {"message": "bad key"}})[0] == "credentials"
    assert status_error(404, {"error": {"message": "model not found"}})[0] == "model"
    assert status_error(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota exceeded"}})[0] == "quota"
    assert status_error(429, {"error": {"status": "RATE_LIMITED", "message": "slow down"}})[0] == "rate_limit"
    assert status_error(503, {"error": {"status": "UNAVAILABLE", "message": "try later"}})[0] == "provider_unavailable"
    assert agent.safe_error(httpx.ReadTimeout("timed out"))[0] == "network_timeout"

def test_groq_tool_argument_parse_failure_is_the_only_retryable_400():
    import httpx
    from app import agent
    bad_tool_output = httpx.Response(400, json={"error": {
        "code": "tool_use_failed", "message": "Failed to parse tool call arguments as JSON",
        "failed_generation": "[redacted from diagnostics]"}})
    other_bad_request = httpx.Response(400, json={"error": {
        "code": "invalid_request_error", "message": "Invalid parameter"}})
    assert agent.is_tool_argument_parse_error(bad_tool_output)
    assert not agent.is_tool_argument_parse_error(other_bad_request)
    assert agent.YES.fullmatch("yes, place the order")
    assert agent.YES.fullmatch("yes please place the order")
    assert not agent.YES.fullmatch("yes, I am thinking about it")
    message = {"role": "assistant", "tool_calls": [{"id": "call-1", "function": {
        "name": "preview_order", "arguments": "{}"}}]}
    pending = {"id": "preview-1", "high": False}
    routed = agent.route_confirmed_preview(message, pending, True)
    assert routed["tool_calls"][0]["function"]["name"] == "place_order"
    assert routed["tool_calls"][0]["function"]["arguments"] == '{"confirmation_id": "preview-1", "confirm_high_value": false}'
    unchanged = {"role": "assistant", "tool_calls": [{"id": "call-2", "function": {
        "name": "preview_order", "arguments": "{}"}}]}
    assert agent.route_confirmed_preview(unchanged, pending, False)["tool_calls"][0]["function"]["name"] == "preview_order"
    assert agent.route_confirmed_preview(unchanged, {"id": "preview-2", "high": True}, True)["tool_calls"][0]["function"]["name"] == "preview_order"

def test_cart_rejects_expired_or_missing_bearer_as_authentication_error():
    from app.main import authenticated
    from fastapi import HTTPException
    for auth in ("", "Bearer not-a-jwt"):
        try:
            authenticated(auth)
            assert False, "Invalid auth must be rejected"
        except HTTPException as e:
            assert e.status_code == 401

def test_reported_protected_routes_and_favicon_have_explicit_responses():
    from fastapi import HTTPException
    from app.main import favicon, get_cart
    try:
        get_cart("Bearer no-longer-valid")
        assert False, "Cart must reject an invalid session"
    except HTTPException as e:
        assert e.status_code == 401
    icon = favicon()
    assert icon.status_code == 200 and icon.media_type == "image/svg+xml"

def test_commerce_routes_and_mcp_tool_contract_exist():
    paths = {route.path for route in app.routes}
    assert {"/api/profile", "/api/restaurants/{restaurant_id}/menu", "/api/dishes", "/api/cart/{dish_id}",
            "/api/orders/preview", "/api/orders", "/api/orders/{order_id}", "/api/orders/{order_id}/cancel", ""} <= paths
    names = {tool.name for tool in mcp._tool_manager.list_tools()}
    assert names == {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}
    status = health()
    assert status["restaurants"] == 120 and status["dishes"] == 3000
    assert status["mcp_tools"] == 8
    assert status["ai_provider"] == "groq"
    assert status["ai_model"] == "openai/gpt-oss-20b"
    assert isinstance(status["ai_configured"], bool)

def test_groq_tool_schema_translation_preserves_mcp_contract():
    from app import agent
    mcp_schema = {"name": "search_restaurants", "description": "Search safe dishes",
                  "inputSchema": {"type": "object", "properties": {"dish": {"type": "string"}}, "required": ["dish"]}}
    tools = agent.openai_tools([mcp_schema])
    assert tools[0]["function"]["parameters"] == mcp_schema["inputSchema"]
    assert tools[0]["type"] == "function"
    assert tools[0]["function"]["name"] == "search_restaurants"
    assert tools[0]["function"]["description"] == "Search safe dishes"
    with pytest.raises(ValueError, match="invalid input schema"):
        agent.openai_tools([{"name": "broken", "inputSchema": {"type": "array"}}])
