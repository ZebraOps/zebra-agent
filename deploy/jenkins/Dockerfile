FROM jenkins/jenkins:lts-jdk21

USER root

# docker CLI（用于在流水线里 docker build / docker push；走宿主 Docker 的 socket）
ARG DOCKER_CLI_VERSION=27.3.1
RUN curl -fsSL "https://mirrors.tuna.tsinghua.edu.cn/docker-ce/linux/static/stable/x86_64/docker-${DOCKER_CLI_VERSION}.tgz" -o /tmp/docker.tgz \
 && tar -xzf /tmp/docker.tgz -C /tmp \
 && cp /tmp/docker/docker /usr/local/bin/docker \
 && chmod +x /usr/local/bin/docker \
 && rm -rf /tmp/docker /tmp/docker.tgz \
 && docker --version

# 只装必需的插件：git 拉代码、workflow 定义 pipeline、credentials 存取 GitLab PAT
# 注：国内几个 Jenkins 镜像站已不提供 update-center.json（实测 TUNA/Huawei 均 404），
# 这里直接用官方 updates.jenkins.io（可达，单个插件 ~8-12s）。
ARG JENKINS_PLUGINS="git workflow-aggregator credentials-binding"
RUN jenkins-plugin-cli --plugins ${JENKINS_PLUGINS}

# 首次启动自动配置：admin 账号 / GitLab 凭据 / zebra-demo pipeline job
COPY init.groovy.d/ /usr/share/jenkins/ref/init.groovy.d/

USER jenkins
