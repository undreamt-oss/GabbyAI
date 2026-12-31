<!--
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

     https://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
Copyright 2026-present Gabby Contributors.
-->

# Lambda smoke deployment

`deploy/lambda_handler.py` adapts the single-agent hosted research example to AWS Lambda
Function URL events with Mangum. It is a low-traffic smoke-deployment option, not a replacement
for the long-running container reference. It uses buffered responses, so do not use it to certify
SSE streaming or container orchestration. The bundled agent has placeholder model and endpoint
values; health and authentication can be checked without a provider credential, but real model
execution cannot.

Build a Python 3.14 ZIP from the locked application dependencies and the `lambda` extra:

```sh
mkdir -p build/lambda/pkg
uv export --frozen --no-dev --extra lambda --no-emit-project --no-hashes \
  --output-file build/lambda/requirements.txt
uv pip install --target build/lambda/pkg -r build/lambda/requirements.txt
uv pip install --target build/lambda/pkg --no-deps .
cp deploy/lambda_handler.py build/lambda/pkg/lambda_handler.py
cp examples/hosted-agent.yaml build/lambda/pkg/agent.yaml
cp -R examples/skills build/lambda/pkg/skills
(cd build/lambda/pkg && zip -qr ../function.zip .)
```

Create an execution role trusted by `lambda.amazonaws.com` with only
`AWSLambdaBasicExecutionRole` for logs. Set a short retention period on the function's CloudWatch
log group. Deploy the ZIP in the project's selected Region with handler
`lambda_handler.handler`, runtime `python3.14`, 256 MB memory, 30-second timeout, and no VPC
attachment. Supply `GABBY_AGENT_CONFIG=/var/task/agent.yaml` and a deployment-generated
`GABBY_API_TOKEN` through protected configuration. The example also requires `MODEL_API_KEY` only
when making a model request; replace the placeholder model ID and endpoint in `agent.yaml` first.

Create a Function URL with `AWS_IAM` authentication. Invoke it with SigV4 credentials; unsigned
requests must be rejected before reaching GabbyAI. SigV4 uses the `Authorization` header, so this
adapter reads GabbyAI's additional secret from `X-Gabby-Token`. For a bounded smoke check, verify
`/health` returns 200, a signed request without `X-Gabby-Token` returns 401 on a run route, and a
signed request with the token and an invalid body returns 422 without contacting a model. Do not
set `AuthType=NONE` for this reference.

Lambda has an Always Free request/compute allowance, but exceeding it or using other AWS services
can incur charges. Function URLs have no separate endpoint charge. A project's Lambda concurrency
quota may prevent reserving concurrency below the account's required unreserved minimum; do not
assume a concurrency reservation exists unless AWS accepted it. Keep the URL IAM-restricted and
monitor usage. The Function URL's buffered response mode and the placeholder model mean this
deployment does not establish production or live-provider acceptance.
