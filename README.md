## ALB と Cognito を連携する場合（ALB を OAuth2 クライアントとして利用する場合）、以下の URL にコールバックする必要あり。

https://DNS/oauth2/idpresponse
https://CNAME/oauth2/idpresponse

https://docs.aws.amazon.com/ja_jp/elasticloadbalancing/latest/application/listener-authenticate-users.html#oidc-requirements

ALB + Cognito 認証を有効にすると、ALB は：

1. Cognito の /oauth2/token でトークン取得
2. Cognito の JWK を使って ID Token の署名・期限・iss/aud を検証
3. 自分が発行した AWSELBAuthSessionCookie をブラウザに付与
4. 以降、その Cookie を見て「認証済み」かどうかを判定し、認証済みならバックエンド（Streamlit）にフォワード

## streamlit でも、以下のように HTTP リクエストのヘッダー情報から、ログインユーザー名を取得可能。

```python
token = st.context.headers.get("x-amzn-oidc-data")
# 本番利用なら JWK を使って署名検証すべき
decoded = jwt.decode(token, options={"verify_signature": False})
decoded.get("email")
```

## References

https://qiita.com/minorun365/items/7ad6c37eb8996e79d631

https://chatgpt.com/c/69226ce8-9f4c-8320-b2cd-07db2f96c8dd
