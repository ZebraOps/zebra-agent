"""把「标准模板」灌进本地平台（幂等：按 name 认领，存在则更新）。

灌的东西：
  1) 部署模板 tpl-standard-skeleton —— Deployment + Service + 探针 + 资源，全占位符
  2) 部署参数：标准资源档 / 小规格档
  3) 构建参数：Python / Go / Node 三套（构建路径、Dockerfile、构建参数）
  4) 构建模板：web-python-build / web-go-build / web-node-build

用法：python deploy/scripts/seed-templates.py [--base http://127.0.0.1:4120]
"""
import argparse
import json
import urllib.request

DEPLOY_SKELETON = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: "{{APP_CODE}}"
  namespace: "{{NAMESPACE}}"
  labels:
    app: "{{APP_CODE}}"
    project: "{{PROJECT_CODE}}"
    env: "{{ENV_CODE}}"
  annotations:
    zebraops.io/image-tag: "{{IMAGE_TAG}}"
    zebraops.io/image-digest: "{{IMAGE_DIGEST}}"
    zebraops.io/deployed-at: "{{DEPLOYED_AT}}"
    zebraops.io/deploy-task: "{{DEPLOY_TASK_ID}}"
    zebraops.io/env-name: "{{ENV_NAME}}"
spec:
  replicas: {{REPLICAS}}
  selector:
    matchLabels:
      app: "{{APP_CODE}}"
  template:
    metadata:
      labels:
        app: "{{APP_CODE}}"
        env: "{{ENV_CODE}}"
    spec:
      containers:
        - name: app
          image: "{{REGISTRY}}/{{HARBOR_PROJECT}}/{{IMAGE_NAME}}:{{IMAGE_TAG}}"
          # Always：同一个 tag 可以被重复推送覆盖，IfNotPresent 会让节点继续用旧镜像，
          # 表现为「流水线明明成功了，线上还是旧代码」。代价是每次启动都问一次 registry。
          imagePullPolicy: Always
          ports:
            - containerPort: {{SERVICE_PORT}}
          resources:
            requests:
              cpu: "{{CPU_REQUEST}}"
              memory: "{{MEM_REQUEST}}"
            limits:
              cpu: "{{CPU_LIMIT}}"
              memory: "{{MEM_LIMIT}}"
          readinessProbe:
            httpGet:
              path: "{{HEALTH_PATH}}"
              port: {{SERVICE_PORT}}
            initialDelaySeconds: {{READINESS_INITIAL_DELAY}}
            periodSeconds: {{READINESS_PERIOD}}
            timeoutSeconds: {{READINESS_TIMEOUT}}
            failureThreshold: {{READINESS_FAILURE}}
            successThreshold: {{READINESS_SUCCESS}}
          livenessProbe:
            tcpSocket:
              port: {{SERVICE_PORT}}
            initialDelaySeconds: {{LIVENESS_INITIAL_DELAY}}
            periodSeconds: {{LIVENESS_PERIOD}}
            timeoutSeconds: {{LIVENESS_TIMEOUT}}
            failureThreshold: {{LIVENESS_FAILURE}}
            successThreshold: {{LIVENESS_SUCCESS}}
          envFrom:
            - configMapRef:
                name: "{{APP_CODE}}-config"
                optional: true
            - secretRef:
                name: "{{APP_CODE}}-secret"
                optional: true
{{#IF ENABLE_HPA}}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: "{{APP_CODE}}-hpa"
  namespace: "{{NAMESPACE}}"
  labels:
    app: "{{APP_CODE}}"
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: "{{APP_CODE}}"
  minReplicas: {{HPA_MIN}}
  maxReplicas: {{HPA_MAX}}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {{HPA_CPU_TARGET}}
{{/IF}}
---
apiVersion: v1
kind: Service
metadata:
  name: "{{APP_CODE}}"
  namespace: "{{NAMESPACE}}"
  labels:
    app: "{{APP_CODE}}"
spec:
  type: ClusterIP
  selector:
    app: "{{APP_CODE}}"
  ports:
    - name: http
      port: {{SERVICE_PORT}}
      targetPort: {{SERVICE_PORT}}
"""

JENKINS_TMPL = """pipeline {
  agent any
  parameters {
    string(name: 'TARGET_BRANCH', defaultValue: 'main')
    string(name: 'Tag', defaultValue: '')
  }
  stages {
    stage('checkout') {
      steps {
        checkout([$class: 'GitSCM',
          branches: [[name: "*/${params.TARGET_BRANCH}"]],
          userRemoteConfigs: [[url: '{{PROJECT_REPO_URL}}', credentialsId: 'gitlab-pat']]])
      }
    }
    stage('build image') {
      steps {
        // 必须用双引号：单引号里 Groovy 不插值，${params.X} 会原样传给 sh → Bad substitution
        sh "docker build -f ${params.DOCKERFILE} -t {{REGISTRY_PUSH}}/{{HARBOR_PROJECT}}/{{IMAGE_NAME}}:${params.Tag} ${params.BUILD_ARGS} ${params.BUILD_PATH}"
      }
    }
    stage('push image') {
      steps {
        sh "docker push {{REGISTRY_PUSH}}/{{HARBOR_PROJECT}}/{{IMAGE_NAME}}:${params.Tag}"
      }
    }
  }
}
"""

DOCKERFILES = {
    "python": "FROM python:3.11-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt\nCOPY . .\nEXPOSE 8000\nCMD [\"python\", \"main.py\"]\n",
    "go": "FROM golang:1.22 AS build\nWORKDIR /src\nCOPY . .\nRUN CGO_ENABLED=0 go build -o /out/app ./...\nFROM gcr.io/distroless/static\nCOPY --from=build /out/app /app\nUSER nonroot\nEXPOSE 8080\nENTRYPOINT [\"/app\"]\n",
    "node": "FROM node:20-alpine\nWORKDIR /app\nCOPY package*.json ./\nRUN npm ci --omit=dev\nCOPY . .\nEXPOSE 3000\nCMD [\"node\", \"dist/main.js\"]\n",
}

PARAMS = {
    "标准资源档": ("deployment", [
        {"key": "REPLICAS", "label": "副本数", "type": "number", "default": "2"},
        {"key": "CPU_REQUEST", "label": "CPU request", "type": "string", "default": "200m"},
        {"key": "CPU_LIMIT", "label": "CPU limit", "type": "string", "default": "1000m"},
        {"key": "MEM_REQUEST", "label": "内存 request", "type": "string", "default": "256Mi"},
        {"key": "MEM_LIMIT", "label": "内存 limit", "type": "string", "default": "512Mi"},
        {"key": "ENABLE_HPA", "label": "启用 HPA", "type": "bool", "default": "true"},
        {"key": "HPA_MIN", "label": "HPA 最小", "type": "number", "default": "2"},
        {"key": "HPA_MAX", "label": "HPA 最大", "type": "number", "default": "6"},
        {"key": "HPA_CPU_TARGET", "label": "HPA CPU 阈值", "type": "number", "default": "70"},
        {"key": "INITIAL_DELAY", "label": "探针初始延迟(秒)", "type": "number", "default": "5"},
        {"key": "LIVENESS_INITIAL_DELAY", "label": "liveness 初始延迟(秒)", "type": "number", "default": "300"},
        {"key": "LIVENESS_PERIOD", "label": "liveness 间隔(秒)", "type": "number", "default": "5"},
        {"key": "LIVENESS_TIMEOUT", "label": "liveness 超时(秒)", "type": "number", "default": "2"},
        {"key": "LIVENESS_FAILURE", "label": "liveness 失败阈值", "type": "number", "default": "10"},
        {"key": "LIVENESS_SUCCESS", "label": "liveness 成功阈值", "type": "number", "default": "1"},
        {"key": "READINESS_INITIAL_DELAY", "label": "readiness 初始延迟(秒)", "type": "number", "default": "30"},
        {"key": "READINESS_PERIOD", "label": "readiness 间隔(秒)", "type": "number", "default": "5"},
        {"key": "READINESS_TIMEOUT", "label": "readiness 超时(秒)", "type": "number", "default": "2"},
        {"key": "READINESS_FAILURE", "label": "readiness 失败阈值", "type": "number", "default": "10"},
        {"key": "READINESS_SUCCESS", "label": "readiness 成功阈值", "type": "number", "default": "1"},
    ]),
    "小规格档": ("deployment", [
        {"key": "REPLICAS", "label": "副本数", "type": "number", "default": "1"},
        {"key": "CPU_REQUEST", "label": "CPU request", "type": "string", "default": "50m"},
        {"key": "CPU_LIMIT", "label": "CPU limit", "type": "string", "default": "300m"},
        {"key": "MEM_REQUEST", "label": "内存 request", "type": "string", "default": "64Mi"},
        {"key": "MEM_LIMIT", "label": "内存 limit", "type": "string", "default": "192Mi"},
        {"key": "ENABLE_HPA", "label": "启用 HPA", "type": "bool", "default": "true"},
        {"key": "HPA_MIN", "label": "HPA 最小", "type": "number", "default": "1"},
        {"key": "HPA_MAX", "label": "HPA 最大", "type": "number", "default": "3"},
        {"key": "HPA_CPU_TARGET", "label": "HPA CPU 阈值", "type": "number", "default": "80"},
        {"key": "INITIAL_DELAY", "label": "探针初始延迟(秒)", "type": "number", "default": "3"},
        {"key": "LIVENESS_INITIAL_DELAY", "label": "liveness 初始延迟(秒)", "type": "number", "default": "300"},
        {"key": "LIVENESS_PERIOD", "label": "liveness 间隔(秒)", "type": "number", "default": "5"},
        {"key": "LIVENESS_TIMEOUT", "label": "liveness 超时(秒)", "type": "number", "default": "2"},
        {"key": "LIVENESS_FAILURE", "label": "liveness 失败阈值", "type": "number", "default": "10"},
        {"key": "LIVENESS_SUCCESS", "label": "liveness 成功阈值", "type": "number", "default": "1"},
        {"key": "READINESS_INITIAL_DELAY", "label": "readiness 初始延迟(秒)", "type": "number", "default": "30"},
        {"key": "READINESS_PERIOD", "label": "readiness 间隔(秒)", "type": "number", "default": "5"},
        {"key": "READINESS_TIMEOUT", "label": "readiness 超时(秒)", "type": "number", "default": "2"},
        {"key": "READINESS_FAILURE", "label": "readiness 失败阈值", "type": "number", "default": "10"},
        {"key": "READINESS_SUCCESS", "label": "readiness 成功阈值", "type": "number", "default": "1"},
    ]),
    "Python 构建参数": ("build", [
        {"key": "BUILD_PATH", "label": "构建上下文", "type": "string", "default": "."},
        {"key": "DOCKERFILE", "label": "Dockerfile", "type": "string", "default": "Dockerfile"},
        {"key": "BUILD_ARGS", "label": "构建参数", "type": "string",
         "default": "--build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"},
    ]),
    "Go 构建参数": ("build", [
        {"key": "BUILD_PATH", "label": "构建上下文", "type": "string", "default": "."},
        {"key": "DOCKERFILE", "label": "Dockerfile", "type": "string", "default": "Dockerfile"},
        {"key": "BUILD_ARGS", "label": "构建参数", "type": "string", "default": "--build-arg GOPROXY=https://goproxy.cn,direct"},
    ]),
    "Node 构建参数": ("build", [
        {"key": "BUILD_PATH", "label": "构建上下文", "type": "string", "default": "."},
        {"key": "DOCKERFILE", "label": "Dockerfile", "type": "string", "default": "Dockerfile"},
        {"key": "BUILD_ARGS", "label": "构建参数", "type": "string", "default": "--build-arg NPM_REGISTRY=https://registry.npmmirror.com"},
    ]),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4120")
    ap.add_argument("--cicd", default="http://127.0.0.1:4123")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    args = ap.parse_args()

    tok = json.loads(urllib.request.urlopen(urllib.request.Request(
        args.base + "/rbac/login/access-token",
        data=json.dumps({"username": args.user, "password": args.password}).encode(),
        headers={"Content-Type": "application/json"})).read().decode())["data"]["token"]

    def call(method, path, body=None):
        req = urllib.request.Request(args.cicd + path, method=method,
                                     data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None,
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "Authorization": "Bearer " + tok, "X-User-Name": "seed"})
        return json.loads(urllib.request.urlopen(req, timeout=60).read().decode())

    # 参数模板
    existing = call("GET", "/api/param-templates")["data"]["records"]
    by_name = {t["name"]: t for t in existing}
    for name, (kind, items) in PARAMS.items():
        payload = {"name": name, "kind": kind, "description": "标准模板配套参数", "items": items}
        if name in by_name:
            call("PUT", f"/api/param-templates/{by_name[name]['id']}", payload)
            print(f"  参数模板更新：{name}")
        else:
            call("POST", "/api/param-templates", payload)
            print(f"  参数模板新建：{name}")

    # 部署模板
    tpls = call("GET", "/api/templates/deployment?size=100")["data"]["records"]
    tpl_by_name = {t["name"]: t for t in tpls}
    skeleton = {"name": "tpl-standard-skeleton", "display_name": "标准骨架（Deployment+Service+探针+资源）",
                "description": "全占位符；配「标准资源档」使用。含 Service、readiness/liveness、requests/limits",
                "template_type": "deployment", "content": DEPLOY_SKELETON}
    if "tpl-standard-skeleton" in tpl_by_name:
        call("PUT", f"/api/templates/deployment/{tpl_by_name['tpl-standard-skeleton']['id']}", skeleton)
        print("  部署模板更新：tpl-standard-skeleton")
    else:
        call("POST", "/api/templates/deployment", skeleton)
        print("  部署模板新建：tpl-standard-skeleton")

    # 构建模板（按语言）
    builds = call("GET", "/api/templates/build?size=100").get("data") or {}
    build_rows = builds.get("records", []) if isinstance(builds, dict) else builds
    build_by_name = {b["name"]: b for b in build_rows}
    for lang in ("python", "go", "node"):
        name = f"web-{lang}-build"
        payload = {"name": name, "language": lang, "creator": "seed", "updater": "seed",
                   "dockerfile": DOCKERFILES[lang], "pipeline": JENKINS_TMPL}
        if name in build_by_name:
            call("PUT", f"/api/templates/build/{build_by_name[name]['id']}", payload)
            print(f"  构建模板更新：{name}")
        else:
            call("POST", "/api/templates/build", payload)
            print(f"  构建模板新建：{name}")

    print("\n完成。下一步：项目详情里给应用选「部署参数档」，环境配置里可按需覆盖单个键。")


if __name__ == "__main__":
    main()
