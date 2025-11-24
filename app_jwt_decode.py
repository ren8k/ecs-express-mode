import asyncio
import json
import os

import jwt
import requests
import streamlit as st
from jwt.algorithms import RSAAlgorithm
from strands import Agent
from strands.tools.mcp import MCPClient
from mcp import stdio_client, StdioServerParameters


# ===========================================================
# 0. 設定値（環境変数から取得）
# ===========================================================
COGNITO_REGION = os.getenv("COGNITO_REGION", "us-east-1")
COGNITO_USER_POOL_ID = os.getenv("COGNITO_USER_POOL_ID")  # 例: "us-east-1_b8y0SXBEk"
COGNITO_CLIENT_ID = os.getenv("COGNITO_CLIENT_ID")        # ユーザープールクライアントID


# ===========================================================
# 1. Cognito の JWK を取得してキャッシュする関数
# ===========================================================
@st.cache_data(show_spinner=False)
def get_cognito_jwks(region: str, user_pool_id: str) -> dict:
    """
    指定した Cognito User Pool の JWK(S) を取得し、キャッシュして返す。
    Streamlit の cache_data で、同一UserPoolへのリクエストを使い回す。
    """
    if not region or not user_pool_id:
        raise ValueError("COGNITO_REGION / COGNITO_USER_POOL_ID が設定されていません。")

    jwks_url = (
        f"https://cognito-idp.{region}.amazonaws.com/"
        f"{user_pool_id}/.well-known/jwks.json"
    )
    resp = requests.get(jwks_url, timeout=5)
    resp.raise_for_status()
    return resp.json()


def verify_and_decode_cognito_jwt(token: str) -> dict:
    """
    Cognito の ID Token(JWT) を JWK を用いて検証し、ペイロードを返す。
    - 署名検証 (RS256)
    - iss / aud / exp チェック
    """
    if not COGNITO_USER_POOL_ID or not COGNITO_CLIENT_ID:
        raise ValueError("COGNITO_USER_POOL_ID / COGNITO_CLIENT_ID が設定されていません。")

    # 1) JWKセットを取得（キャッシュ利用）
    jwks = get_cognito_jwks(COGNITO_REGION, COGNITO_USER_POOL_ID)

    # 2) ヘッダから kid を取得
    headers = jwt.get_unverified_header(token)
    kid = headers.get("kid")
    if not kid:
        raise ValueError("JWT ヘッダに kid が含まれていません。")

    # 3) kid に一致する公開鍵を探す
    key_data = next((k for k in jwks["keys"] if k.get("kid") == kid), None)
    if key_data is None:
        raise ValueError("対応する公開鍵(JWK)が見つかりません。kid 不一致。")

    public_key = RSAAlgorithm.from_jwk(json.dumps(key_data))

    # 4) 署名・iss・aud・exp を検証
    issuer = f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}"
    decoded = jwt.decode(
        token,
        public_key,
        algorithms=["RS256"],
        audience=COGNITO_CLIENT_ID,
        issuer=issuer,
    )
    return decoded


# ===========================================================
# 2. ALB → ECS に付与される OIDC ヘッダーを読み取る関数
# ===========================================================
def get_user_info() -> dict | None:
    """
    ALB が付与する x-amzn-oidc-data ヘッダーを読み取り、
    Cognito の ID Token を **署名検証付き**でデコードしてユーザー情報を返す。
    """
    token = st.context.headers.get("x-amzn-oidc-data")
    if not token:
        return None

    try:
        decoded = verify_and_decode_cognito_jwt(token)
        return decoded
    except Exception as e:
        # サイドバーにだけエラー表示（メインUIはなるべく壊さない）
        with st.sidebar:
            st.error(f"JWT 検証に失敗しました: {e}")
        return None


# ===========================================================
# 3. Strands のストリーミング処理を実行する関数
# ===========================================================
async def run_stream(agent, prompt, container, state):
    """
    Strands の `agent.stream_async` をストリーミングしながら
    テキスト＆ツール実行ステータスを Streamlit 上に反映する。
    """
    async for event in agent.stream_async(prompt):
        current_tool = event.get('current_tool_use', {})
        tool_id = current_tool.get('toolUseId')
        tool_name = current_tool.get('name')

        # ツール実行を検出して表示
        if tool_id and tool_name and tool_id not in state["shown_tools"]:
            state["shown_tools"].add(tool_id)
            if state["buffer"]:
                state["text_holder"].markdown(state["buffer"])
                state["buffer"] = ""
            container.info(f"🔧 **{tool_name}** ツールを実行中...")
            state["text_holder"] = container.empty()

        # テキストを抽出して表示
        if event.get('data'):
            state["buffer"] += event['data']
            state["text_holder"].markdown(state["buffer"] + "▌")

    # 最終表示
    if state["buffer"]:
        state["text_holder"].markdown(state["buffer"])


# ===========================================================
# 4. メイン UI（サイドバー + チャット部分）
# ===========================================================
def main():
    # ------------------------------
    # ログインユーザー情報を取得
    # ------------------------------
    user = get_user_info()

    # --- サイドバーにユーザー名表示 ---
    with st.sidebar:
        st.header("🔐 ユーザー情報")

        if user:
            # email or cognito:username を優先的に表示
            username = user.get("email") or user.get("cognito:username") or "不明なユーザー"
            st.success(f"ようこそ、**{username}** さん！")
        else:
            st.warning("ユーザー情報が取得できませんでした。")

    # ------------------------------
    # メインアプリ（チャットUI）
    # ------------------------------
    st.title("Strands MCPエージェント")
    st.text("AWSナレッジMCPサーバー × Nova Premier")

    prompt = st.chat_input("質問を入力")
    if not prompt:
        return

    # ユーザーのプロンプトを表示
    with st.chat_message("user"):
        st.markdown(prompt)

    # アシスタントの応答領域
    with st.chat_message("assistant"):
        with st.spinner("考え中…"):

            # ------------------------------
            # MCP クライアント作成
            # ------------------------------
            client = MCPClient(lambda: stdio_client(
                StdioServerParameters(
                    command="uvx",
                    args=["awslabs.aws-documentation-mcp-server@latest"]
                )
            ))

            with client:
                # ------------------------------
                # Strands エージェント生成
                # ------------------------------
                agent = Agent(
                    model="us.amazon.nova-premier-v1:0",
                    system_prompt="思考も回答も日本語で行ってください。",
                    tools=client.list_tools_sync()
                )

                # 描画用の状態を持つコンテナ
                container = st.container()
                state = {
                    "text_holder": container.empty(),
                    "buffer": "",
                    "shown_tools": set()
                }

                # ------------------------------
                # ストリーミング実行
                # ------------------------------
                asyncio.run(run_stream(agent, prompt, container, state))


# ===========================================================
# 5. 実行
# ===========================================================
if __name__ == "__main__":
    main()
