# 第三方组件声明

此目录列出随本仓库分发的第三方文件；通过 Python 包管理器安装、但未随仓分发的依赖，其许可证由各自发行包提供。

## Apache ECharts 5.5.1

- 文件：`static/echarts.min.js`（未修改的官方压缩发行文件）
- 项目：https://echarts.apache.org/ （https://github.com/apache/echarts）
- 许可：Apache License 2.0；版权及其他声明保留在原文件头部。
- Apache 2.0 全文：`LICENSE-APACHE-2.0.txt`。
- 该压缩包还内嵌了第三方组件的许可声明，例如 Microsoft tslib 的许可文本；这些声明随原始文件保留。

## 未随本仓库分发的组件

- Python 运行时依赖见 `requirements.txt`，例如 FastAPI、Uvicorn、Jinja2、python-docx、PyMuPDF、openpyxl 等。它们拥有各自的许可证，本项目未将这些库的源码或 wheel 提交到 Git 仓库。
- 示例文档中出现的部门、岗位、公司、员工名、日期、流程和数值均为合成或通用教学示例，并非真实组织资料；示例文件不是任何监管机构或企业的官方文件。
