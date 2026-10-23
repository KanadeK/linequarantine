# LineQuarantine 中文说明

把 JSONL 的有效行和拒绝行分开保存，同时保留全部原始字节、顺序、行号、偏移与 SHA-256。之后可以逐字节恢复原文件，包括无效 UTF-8、CRLF 和没有结尾换行的末行。适合数据导入前检查与损坏记录排查。

Python 3.11+，无运行时依赖，完全本地运行。

```console
python -m pip install .
linequarantine split events.jsonl --output review
linequarantine verify review
linequarantine reconstruct review --output original-recovered.jsonl
python examples/demo.py
```

split 在成功生成含拒绝行的 bundle 后退出 1；全部接受时退出 0。verify/reconstruct 成功退出 0。操作、格式或完整性错误退出 2。输出目录及恢复文件必须尚不存在，不覆盖用户数据。

默认每行上限 1 MiB（含换行），可用 `--max-line-bytes` 调整至最多 64 MiB。超大行流式保存到 `rejected.bin`。拒绝重复键、非标准 NaN/Infinity、BOM、无效编码、空行、不完整 JSON、未配对代理字符及超过 128 层的嵌套。标量与 null 可以接受。

`accepted.jsonl` 与 `rejected.bin` 均包含原始内容；`ledger.jsonl` 记录逐行元数据；最后写入的 `receipt.json` 记录完整性收据。控制台和元数据不输出记录正文。程序不脱敏、不加密、不修复记录，也不证明内容满足业务 schema。哈希只能验证对可信收据的一致性，不能证明来源真实性。

请使用稳定的普通输入文件。POSIX 请求私有目录/恢复文件权限；Windows 继承目标位置 ACL。进程被强制停止可能留下没有收据的不完整目录。卸载用 `python -m pip uninstall linequarantine`，按需自行清理 bundle、恢复文件与虚拟环境。完整限制见 [英文说明](README.md)。
