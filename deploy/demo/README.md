# 演示栈已独立成仓库

一键演示栈源仓位于 **[`zebra-demo`](https://github.com/ZebraOps/zebra-demo)**（并自动同步至项目门面仓 **[`zebraops`](https://github.com/ZebraOps/zebraops)** 的 `demo/` 目录）。

起栈方式：

```bash
git clone https://github.com/ZebraOps/zebra-demo.git
cd zebra-demo && bash demo/up.sh
```

本目录不再保留任何演示编排脚本，避免两份副本各自漂移。
