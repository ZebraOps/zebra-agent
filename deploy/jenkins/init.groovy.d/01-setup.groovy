// Jenkins 首次启动的自动化配置（放在 /usr/share/jenkins/ref/init.groovy.d/ 下由镜像带入）
// 目标：跳过 setup wizard，直接产出可用状态——admin 账号、GitLab 凭据、zebra-demo pipeline job
import jenkins.model.*
import hudson.security.*
import com.cloudbees.plugins.credentials.*
import com.cloudbees.plugins.credentials.domains.Domain
import com.cloudbees.plugins.credentials.impl.UsernamePasswordCredentialsImpl
import org.jenkinsci.plugins.workflow.job.WorkflowJob
import org.jenkinsci.plugins.workflow.cps.CpsScmFlowDefinition
import hudson.plugins.git.*

def env = System.getenv()
def instance = Jenkins.get()

def adminPass = env['JENKINS_ADMIN_PASS'] ?: 'admin-local-2026'
def glUser    = env['GITLAB_USER'] ?: 'iamnumachen'
def glToken   = env['GITLAB_TOKEN'] ?: ''
def glNs      = env['GITLAB_NAMESPACE'] ?: 'zebra-ops'
def repoUrl   = "https://gitlab.com/${glNs}/zebra-demo.git"

// 1) 本地用户 + 全权限（仅内网/localhost 使用）
// 注意：新版 Jenkins 默认 realm 已经是 HudsonPrivateSecurityRealm（只是没有账号），
// 所以不能靠 `instanceof` 判断要不要建号——那样会跳过建号，最后 API 401。
def realm = instance.getSecurityRealm()
if (!(realm instanceof HudsonPrivateSecurityRealm)) {
    realm = new HudsonPrivateSecurityRealm(false)
    instance.setSecurityRealm(realm)
    println "[init] switched to HudsonPrivateSecurityRealm"
}
try {
    realm.createAccount('admin', adminPass)
    println "[init] admin account created"
} catch (Exception e) {
    println "[init] admin account already exists: ${e.class.simpleName}"
}
instance.setAuthorizationStrategy(new FullControlOnceLoggedInAuthorizationStrategy())
instance.save()

// 2) GitLab PAT 凭据
def store = SystemCredentialsProvider.getInstance().getStore()
if (!store.getCredentials(Domain.global()).any { it.id == 'gitlab-pat' }) {
    if (glToken) {
        store.addCredentials(Domain.global(), new UsernamePasswordCredentialsImpl(
            CredentialsScope.GLOBAL, 'gitlab-pat', 'gitlab.com PAT', glUser, glToken))
        println "[init] gitlab-pat credential added"
    } else {
        println "[init] WARN: GITLAB_TOKEN empty, skip credential"
    }
}

// 3) pipeline job：SCM 指向 gitlab.com 的 zebra-demo
if (instance.getItem('zebra-demo') == null) {
    def job = instance.createProject(WorkflowJob, 'zebra-demo')
    job.setDescription('ZebraOps 链路验证：GitLab -> Jenkins -> registry:2')
    def scm = new GitSCM(
        [new UserRemoteConfig(repoUrl, null, null, 'gitlab-pat')],
        [new BranchSpec('*/main')],
        false, [], null, null, [])
    job.definition = new CpsScmFlowDefinition(scm, 'Jenkinsfile')
    job.save()
    println "[init] pipeline job zebra-demo created -> ${repoUrl}"
}
