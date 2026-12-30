把可信的静态 AArch64 Linux ELF 放在这里，在上层目录运行 bash sandbox.command。
可选配置为 batches.json、ksim.json 和 sandbox.json。完整说明见 docs/sandbox.md。
目录为空时会复现两套内置实验。要忽略本目录并重新跑内置实验，运行 bash sandbox.command --reproduce。
此目录下的自定义文件由 Git 忽略。
