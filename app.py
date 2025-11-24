import asyncio
import streamlit as st
import jwt
from strands import Agent
from strands.tools.mcp import MCPClient
from mcp import stdio_client, StdioServerParameters


# ===========================================================
# 1. ALB → ECS に付与される OIDC ヘッダーを読み取る関数
# ===========================================================
def get_user_info() -> dict | None:
    """
    ALB が付与する x-amzn-oidc-data ヘッダーを読み取り、
    Cognito の ID Token をデコードしてユーザー情報を返す。
    """
    token = st.context.headers.get("x-amzn-oidc-data")
    if not token:
        return None

    try:
        # 本番利用なら JWK を使って署名検証すべきだが、
        # ここでは簡易的に verify_signature を無効化
        decoded = jwt.decode(token, options={"verify_signature": False})
        return decoded
    except Exception as e:
        st.sidebar.error(f"JWT デコードに失敗しました: {e}")
        return None


# ===========================================================
# 2. Strands のストリーミング処理を実行する関数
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
# 3. メイン UI（サイドバー + チャット部分）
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
# 4. 実行
# ===========================================================
if __name__ == "__main__":
    main()
