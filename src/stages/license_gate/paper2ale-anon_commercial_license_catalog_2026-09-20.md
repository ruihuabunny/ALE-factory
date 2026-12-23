# paper2ale-anon：允许商用的许可证目录与 license gate 建议

核验日期：2026-09-20。SPDX 数据版本：3.29.0；数据声明的发布日期：2026-09-16。

本目录列出 190 条 SPDX 标识，包含版本与变体，不能解释为 190 个互不相关的许可证家族。范围为：SPDX 数据中所有未废弃、标为 OSI 批准的 141 条；另有未废弃、标为 FSF 自由许可证但未标为 OSI 批准的 46 条；以及单独核对的 3 条内容／数据库授权。

这是一份范围明确、可复核的目录，并非全球所有可商用许可证的全集。自定义授权、单独购买的商业授权、其他标准许可证与未来版本都可能允许商用；未被本目录收录不代表禁止商用。SPDX 也收录限制商业用途的许可证，不能直接把整个 SPDX License List 当成商用白名单。[SPDX License List](https://spdx.org/licenses/)

“允许商用”指在许可证覆盖的权利范围内、遵守其条款时可以用于商业目的，不等于所有使用方式均获许可，也不等于已经完成某个仓库、训练流程或交付物的审查。OSI 明确说明，所有开源软件都允许商业使用；copyleft 许可证同样如此。[OSI FAQ](https://opensource.org/faq#commercial)

## 如何阅读这份目录

- A 表完整列出本次 SPDX 数据中 `isOsiApproved == true` 且 `isDeprecatedLicenseId == false` 的条目。商用许可结论来自 OSI 的开源定义；OSI 状态来自 SPDX 的元数据。本目录未逐项完成条款审计，亦未声称与 OSI 网站实时列表完全同步。
- B 表完整列出 `isFsfLibre == true`、未标为 OSI 批准、且标识未废弃的条目。其商用许可归类根据自由许可证状态推定；仍需核对具体条款和适用对象。文档、字体等授权不应直接替代软件授权。
- C 表为单独阅读官方条款后补充的授权。它们不都允许分发改编内容。
- SPDX 的 deprecated 是标识维护状态，不代表原许可失效或禁止商用。本目录排除旧标识以避免重复；仓库中的旧标识应按实际文本确定版本，不能擅自把 `GPL-2.0` 当成 `GPL-2.0-or-later`。

来源：[本次下载的 SPDX 官方数据入口](https://raw.githubusercontent.com/spdx/license-list-data/main/json/licenses.json)、[SPDX 官方仓库](https://github.com/spdx/license-list-data)、[OSI 官方目录](https://opensource.org/licenses)。`main` 会变化，因此复用时需记录数据版本和核验日期。

## paper2ale-anon 常见许可证的处理建议

下列是工程政策建议；“优先处理”不是无条件通过。

| 类别 | 常见 SPDX 标识 | 商用及交付时的要点 | 初版建议 |
| --- | --- | --- | --- |
| 常见宽松软件许可 | `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC` | 允许商用；按原文保留版权、许可、免责声明等；BSD-3-Clause 另有不得借作者名义背书的要求 | 优先建立明确的义务规则 |
| Apache | `Apache-2.0` | 允许商用；分发时附许可、保留相关声明、标注修改，原项目有适用 NOTICE 时保留其声明；包含明确的专利授权条款 | 优先建立明确的义务规则 |
| 其他宽松软件许可 | `0BSD`, `MIT-0`, `BSL-1.0`, `Zlib`, `NCSA`, `PostgreSQL`, `UPL-1.0`, `MulanPSL-2.0`, `BlueOak-1.0.0`, `Unlicense` | 均允许商用，但声明保留、修改标注等要求不同，不能用 MIT 的规则覆盖全部 | 逐项补充义务规则 |
| 文件／库等范围的 copyleft | `MPL-2.0`, `LGPL-2.1-only`, `LGPL-2.1-or-later`, `LGPL-3.0-only`, `LGPL-3.0-or-later`, `EPL-2.0`, `CDDL-1.0` | 允许商用；核对分发受许可部分的源码义务、修改范围以及 LGPL 的库替换／重新链接等条件；这些许可证的边界并不完全相同 | 依实际使用与交付方式审查 |
| GPL | `GPL-2.0-only`, `GPL-2.0-or-later`, `GPL-3.0-only`, `GPL-3.0-or-later` | 允许商用；交付受 GPL 覆盖的代码或其衍生作品时，要遵守对应许可和源码提供义务；不能因此推导所有独立生成结果都受 GPL 约束 | 依交付范围审查 |
| AGPL | `AGPL-3.0-only`, `AGPL-3.0-or-later` | 允许商用；除分发条件外，修改后的程序支持网络交互时，须向与其远程交互的用户提供对应源码获取机会 | 依修改、网络使用和交付方式审查 |
| 内容／数据 | `CC0-1.0`, `CC-BY-4.0` | 允许商用；CC BY 要求相应署名、许可信息和修改说明；CC0 不授予专利、商标等全部其他权利 | 按资产单独核验 |
| 内容／数据库的 share-alike | `CC-BY-SA-4.0`, `ODbL-1.0` | 允许商用；分享改编作品／衍生数据库等场景存在相应许可义务，二者的适用范围不同 | 依产物内容和分发方式审查 |
| 不允许分享改编内容 | `CC-BY-ND-4.0` | 允许商业分享未改编作品并遵守署名等条件；4.0 允许制作但不允许分享改编材料，不能等同于禁止所有内部修改 | 若任务需要交付改编材料，不能仅依赖此授权 |
| 数据库授权 | `ODC-By-1.0`, `PDDL-1.0` | 允许相应数据库的商业使用；ODC-By 有署名条件；数据库内各项内容的权利可能需另查 | 按数据库及内容分别核验 |

依据：[MIT](https://opensource.org/license/mit)、[Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0)、[MPL FAQ](https://www.mozilla.org/en-US/MPL/2.0/FAQ/)、[LGPL 3.0](https://opensource.org/license/lgpl-3-0)、[AGPL 3.0](https://opensource.org/license/agpl-3.0)、[CC 许可证说明](https://creativecommons.org/cc-licenses/)、[CC0](https://creativecommons.org/publicdomain/zero/1.0/)、[Open Data Commons](https://opendatacommons.org/licenses/)。

## A. SPDX 标为 OSI 批准的全部未废弃标识：141 条

本表包括代码、文档、字体、硬件等不同类型的许可。仅说明这些标识符合本目录的收录规则，不是 paper2ale-anon 的自动通过清单。

| SPDX 标识 | 许可证名称 | 条款 |
| --- | --- | --- |
| `0BSD` | BSD Zero Clause License | [SPDX 原文](https://spdx.org/licenses/0BSD.html) |
| `AAL` | Attribution Assurance License | [SPDX 原文](https://spdx.org/licenses/AAL.html) |
| `AFL-1.1` | Academic Free License v1.1 | [SPDX 原文](https://spdx.org/licenses/AFL-1.1.html) |
| `AFL-1.2` | Academic Free License v1.2 | [SPDX 原文](https://spdx.org/licenses/AFL-1.2.html) |
| `AFL-2.0` | Academic Free License v2.0 | [SPDX 原文](https://spdx.org/licenses/AFL-2.0.html) |
| `AFL-2.1` | Academic Free License v2.1 | [SPDX 原文](https://spdx.org/licenses/AFL-2.1.html) |
| `AFL-3.0` | Academic Free License v3.0 | [SPDX 原文](https://spdx.org/licenses/AFL-3.0.html) |
| `AGPL-3.0-only` | GNU Affero General Public License v3.0 only | [SPDX 原文](https://spdx.org/licenses/AGPL-3.0-only.html) |
| `AGPL-3.0-or-later` | GNU Affero General Public License v3.0 or later | [SPDX 原文](https://spdx.org/licenses/AGPL-3.0-or-later.html) |
| `ALGLIB-Documentation` | ALGLIB Documentation License | [SPDX 原文](https://spdx.org/licenses/ALGLIB-Documentation.html) |
| `Apache-1.1` | Apache License 1.1 | [SPDX 原文](https://spdx.org/licenses/Apache-1.1.html) |
| `Apache-2.0` | Apache License 2.0 | [SPDX 原文](https://spdx.org/licenses/Apache-2.0.html) |
| `APL-1.0` | Adaptive Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/APL-1.0.html) |
| `APSL-1.0` | Apple Public Source License 1.0 | [SPDX 原文](https://spdx.org/licenses/APSL-1.0.html) |
| `APSL-1.1` | Apple Public Source License 1.1 | [SPDX 原文](https://spdx.org/licenses/APSL-1.1.html) |
| `APSL-1.2` | Apple Public Source License 1.2 | [SPDX 原文](https://spdx.org/licenses/APSL-1.2.html) |
| `APSL-2.0` | Apple Public Source License 2.0 | [SPDX 原文](https://spdx.org/licenses/APSL-2.0.html) |
| `Artistic-1.0` | Artistic License 1.0 | [SPDX 原文](https://spdx.org/licenses/Artistic-1.0.html) |
| `Artistic-1.0-cl8` | Artistic License 1.0 w/clause 8 | [SPDX 原文](https://spdx.org/licenses/Artistic-1.0-cl8.html) |
| `Artistic-1.0-Perl` | Artistic License 1.0 (Perl) | [SPDX 原文](https://spdx.org/licenses/Artistic-1.0-Perl.html) |
| `Artistic-2.0` | Artistic License 2.0 | [SPDX 原文](https://spdx.org/licenses/Artistic-2.0.html) |
| `BlueOak-1.0.0` | Blue Oak Model License 1.0.0 | [SPDX 原文](https://spdx.org/licenses/BlueOak-1.0.0.html) |
| `BSD-1-Clause` | BSD 1-Clause License | [SPDX 原文](https://spdx.org/licenses/BSD-1-Clause.html) |
| `BSD-2-Clause` | BSD 2-Clause "Simplified" License | [SPDX 原文](https://spdx.org/licenses/BSD-2-Clause.html) |
| `BSD-2-Clause-Patent` | BSD-2-Clause Plus Patent License | [SPDX 原文](https://spdx.org/licenses/BSD-2-Clause-Patent.html) |
| `BSD-3-Clause` | BSD 3-Clause "New" or "Revised" License | [SPDX 原文](https://spdx.org/licenses/BSD-3-Clause.html) |
| `BSD-3-Clause-LBNL` | Lawrence Berkeley National Labs BSD variant license | [SPDX 原文](https://spdx.org/licenses/BSD-3-Clause-LBNL.html) |
| `BSD-3-Clause-Open-MPI` | BSD 3-Clause Open MPI variant | [SPDX 原文](https://spdx.org/licenses/BSD-3-Clause-Open-MPI.html) |
| `BSD-ask-to-endorse` | BSD - ask to endorse | [SPDX 原文](https://spdx.org/licenses/BSD-ask-to-endorse.html) |
| `BSL-1.0` | Boost Software License 1.0 | [SPDX 原文](https://spdx.org/licenses/BSL-1.0.html) |
| `CAL-1.0` | Cryptographic Autonomy License 1.0 | [SPDX 原文](https://spdx.org/licenses/CAL-1.0.html) |
| `CAL-1.0-Combined-Work-Exception` | Cryptographic Autonomy License 1.0 (Combined Work Exception) | [SPDX 原文](https://spdx.org/licenses/CAL-1.0-Combined-Work-Exception.html) |
| `CATOSL-1.1` | Computer Associates Trusted Open Source License 1.1 | [SPDX 原文](https://spdx.org/licenses/CATOSL-1.1.html) |
| `CDDL-1.0` | Common Development and Distribution License 1.0 | [SPDX 原文](https://spdx.org/licenses/CDDL-1.0.html) |
| `CDDL-1.1` | Common Development and Distribution License 1.1 | [SPDX 原文](https://spdx.org/licenses/CDDL-1.1.html) |
| `CECILL-2.1` | CeCILL Free Software License Agreement v2.1 | [SPDX 原文](https://spdx.org/licenses/CECILL-2.1.html) |
| `CERN-OHL-P-2.0` | CERN Open Hardware Licence Version 2 - Permissive | [SPDX 原文](https://spdx.org/licenses/CERN-OHL-P-2.0.html) |
| `CERN-OHL-S-2.0` | CERN Open Hardware Licence Version 2 - Strongly Reciprocal | [SPDX 原文](https://spdx.org/licenses/CERN-OHL-S-2.0.html) |
| `CERN-OHL-W-2.0` | CERN Open Hardware Licence Version 2 - Weakly Reciprocal | [SPDX 原文](https://spdx.org/licenses/CERN-OHL-W-2.0.html) |
| `CNRI-Python` | CNRI Python License | [SPDX 原文](https://spdx.org/licenses/CNRI-Python.html) |
| `CNRI-Python-GPL-Compatible` | CNRI Python Open Source GPL Compatible License Agreement | [SPDX 原文](https://spdx.org/licenses/CNRI-Python-GPL-Compatible.html) |
| `CPAL-1.0` | Common Public Attribution License 1.0 | [SPDX 原文](https://spdx.org/licenses/CPAL-1.0.html) |
| `CPL-1.0` | Common Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/CPL-1.0.html) |
| `CUA-OPL-1.0` | CUA Office Public License v1.0 | [SPDX 原文](https://spdx.org/licenses/CUA-OPL-1.0.html) |
| `curl` | curl License | [SPDX 原文](https://spdx.org/licenses/curl.html) |
| `ECL-1.0` | Educational Community License v1.0 | [SPDX 原文](https://spdx.org/licenses/ECL-1.0.html) |
| `ECL-2.0` | Educational Community License v2.0 | [SPDX 原文](https://spdx.org/licenses/ECL-2.0.html) |
| `EFL-1.0` | Eiffel Forum License v1.0 | [SPDX 原文](https://spdx.org/licenses/EFL-1.0.html) |
| `EFL-2.0` | Eiffel Forum License v2.0 | [SPDX 原文](https://spdx.org/licenses/EFL-2.0.html) |
| `Entessa` | Entessa Public License v1.0 | [SPDX 原文](https://spdx.org/licenses/Entessa.html) |
| `EPL-1.0` | Eclipse Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/EPL-1.0.html) |
| `EPL-2.0` | Eclipse Public License 2.0 | [SPDX 原文](https://spdx.org/licenses/EPL-2.0.html) |
| `EUDatagrid` | EU DataGrid Software License | [SPDX 原文](https://spdx.org/licenses/EUDatagrid.html) |
| `EUPL-1.1` | European Union Public License 1.1 | [SPDX 原文](https://spdx.org/licenses/EUPL-1.1.html) |
| `EUPL-1.2` | European Union Public License 1.2 | [SPDX 原文](https://spdx.org/licenses/EUPL-1.2.html) |
| `Fair` | Fair License | [SPDX 原文](https://spdx.org/licenses/Fair.html) |
| `Frameworx-1.0` | Frameworx Open License 1.0 | [SPDX 原文](https://spdx.org/licenses/Frameworx-1.0.html) |
| `GPL-2.0-only` | GNU General Public License v2.0 only | [SPDX 原文](https://spdx.org/licenses/GPL-2.0-only.html) |
| `GPL-2.0-or-later` | GNU General Public License v2.0 or later | [SPDX 原文](https://spdx.org/licenses/GPL-2.0-or-later.html) |
| `GPL-3.0-only` | GNU General Public License v3.0 only | [SPDX 原文](https://spdx.org/licenses/GPL-3.0-only.html) |
| `GPL-3.0-or-later` | GNU General Public License v3.0 or later | [SPDX 原文](https://spdx.org/licenses/GPL-3.0-or-later.html) |
| `HPND` | Historical Permission Notice and Disclaimer | [SPDX 原文](https://spdx.org/licenses/HPND.html) |
| `ICU` | ICU License | [SPDX 原文](https://spdx.org/licenses/ICU.html) |
| `Intel` | Intel Open Source License | [SPDX 原文](https://spdx.org/licenses/Intel.html) |
| `IPA` | IPA Font License | [SPDX 原文](https://spdx.org/licenses/IPA.html) |
| `IPL-1.0` | IBM Public License v1.0 | [SPDX 原文](https://spdx.org/licenses/IPL-1.0.html) |
| `ISC` | ISC License | [SPDX 原文](https://spdx.org/licenses/ISC.html) |
| `Jam` | Jam License | [SPDX 原文](https://spdx.org/licenses/Jam.html) |
| `LGPL-2.0-only` | GNU Library General Public License v2 only | [SPDX 原文](https://spdx.org/licenses/LGPL-2.0-only.html) |
| `LGPL-2.0-or-later` | GNU Library General Public License v2 or later | [SPDX 原文](https://spdx.org/licenses/LGPL-2.0-or-later.html) |
| `LGPL-2.1-only` | GNU Lesser General Public License v2.1 only | [SPDX 原文](https://spdx.org/licenses/LGPL-2.1-only.html) |
| `LGPL-2.1-or-later` | GNU Lesser General Public License v2.1 or later | [SPDX 原文](https://spdx.org/licenses/LGPL-2.1-or-later.html) |
| `LGPL-3.0-only` | GNU Lesser General Public License v3.0 only | [SPDX 原文](https://spdx.org/licenses/LGPL-3.0-only.html) |
| `LGPL-3.0-or-later` | GNU Lesser General Public License v3.0 or later | [SPDX 原文](https://spdx.org/licenses/LGPL-3.0-or-later.html) |
| `LiLiQ-P-1.1` | Licence Libre du Québec – Permissive version 1.1 | [SPDX 原文](https://spdx.org/licenses/LiLiQ-P-1.1.html) |
| `LiLiQ-R-1.1` | Licence Libre du Québec – Réciprocité version 1.1 | [SPDX 原文](https://spdx.org/licenses/LiLiQ-R-1.1.html) |
| `LiLiQ-Rplus-1.1` | Licence Libre du Québec – Réciprocité forte version 1.1 | [SPDX 原文](https://spdx.org/licenses/LiLiQ-Rplus-1.1.html) |
| `LPL-1.0` | Lucent Public License Version 1.0 | [SPDX 原文](https://spdx.org/licenses/LPL-1.0.html) |
| `LPL-1.02` | Lucent Public License v1.02 | [SPDX 原文](https://spdx.org/licenses/LPL-1.02.html) |
| `LPPL-1.3c` | LaTeX Project Public License v1.3c | [SPDX 原文](https://spdx.org/licenses/LPPL-1.3c.html) |
| `MirOS` | The MirOS Licence | [SPDX 原文](https://spdx.org/licenses/MirOS.html) |
| `MIT` | MIT License | [SPDX 原文](https://spdx.org/licenses/MIT.html) |
| `MIT-0` | MIT No Attribution | [SPDX 原文](https://spdx.org/licenses/MIT-0.html) |
| `MIT-Modern-Variant` | MIT License Modern Variant | [SPDX 原文](https://spdx.org/licenses/MIT-Modern-Variant.html) |
| `Motosoto` | Motosoto License | [SPDX 原文](https://spdx.org/licenses/Motosoto.html) |
| `MPL-1.0` | Mozilla Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/MPL-1.0.html) |
| `MPL-1.1` | Mozilla Public License 1.1 | [SPDX 原文](https://spdx.org/licenses/MPL-1.1.html) |
| `MPL-2.0` | Mozilla Public License 2.0 | [SPDX 原文](https://spdx.org/licenses/MPL-2.0.html) |
| `MPL-2.0-no-copyleft-exception` | Mozilla Public License 2.0 (no copyleft exception) | [SPDX 原文](https://spdx.org/licenses/MPL-2.0-no-copyleft-exception.html) |
| `MS-PL` | Microsoft Public License | [SPDX 原文](https://spdx.org/licenses/MS-PL.html) |
| `MS-RL` | Microsoft Reciprocal License | [SPDX 原文](https://spdx.org/licenses/MS-RL.html) |
| `MulanPSL-2.0` | Mulan Permissive Software License, Version 2 | [SPDX 原文](https://spdx.org/licenses/MulanPSL-2.0.html) |
| `Multics` | Multics License | [SPDX 原文](https://spdx.org/licenses/Multics.html) |
| `NASA-1.3` | NASA Open Source Agreement 1.3 | [SPDX 原文](https://spdx.org/licenses/NASA-1.3.html) |
| `Naumen` | Naumen Public License | [SPDX 原文](https://spdx.org/licenses/Naumen.html) |
| `NCSA` | University of Illinois/NCSA Open Source License | [SPDX 原文](https://spdx.org/licenses/NCSA.html) |
| `NGPL` | Nethack General Public License | [SPDX 原文](https://spdx.org/licenses/NGPL.html) |
| `Nokia` | Nokia Open Source License | [SPDX 原文](https://spdx.org/licenses/Nokia.html) |
| `NPOSL-3.0` | Non-Profit Open Software License 3.0 | [SPDX 原文](https://spdx.org/licenses/NPOSL-3.0.html) |
| `NTP` | NTP License | [SPDX 原文](https://spdx.org/licenses/NTP.html) |
| `OCLC-2.0` | OCLC Research Public License 2.0 | [SPDX 原文](https://spdx.org/licenses/OCLC-2.0.html) |
| `OFL-1.1` | SIL Open Font License 1.1 | [SPDX 原文](https://spdx.org/licenses/OFL-1.1.html) |
| `OFL-1.1-no-RFN` | SIL Open Font License 1.1 with no Reserved Font Name | [SPDX 原文](https://spdx.org/licenses/OFL-1.1-no-RFN.html) |
| `OFL-1.1-RFN` | SIL Open Font License 1.1 with Reserved Font Name | [SPDX 原文](https://spdx.org/licenses/OFL-1.1-RFN.html) |
| `OGTSL` | Open Group Test Suite License | [SPDX 原文](https://spdx.org/licenses/OGTSL.html) |
| `OLDAP-2.8` | Open LDAP Public License v2.8 | [SPDX 原文](https://spdx.org/licenses/OLDAP-2.8.html) |
| `OLFL-1.3` | Open Logistics Foundation License Version 1.3 | [SPDX 原文](https://spdx.org/licenses/OLFL-1.3.html) |
| `OSC-1.0` | OSC License 1.0 | [SPDX 原文](https://spdx.org/licenses/OSC-1.0.html) |
| `OSET-PL-2.1` | OSET Public License version 2.1 | [SPDX 原文](https://spdx.org/licenses/OSET-PL-2.1.html) |
| `OSL-1.0` | Open Software License 1.0 | [SPDX 原文](https://spdx.org/licenses/OSL-1.0.html) |
| `OSL-2.0` | Open Software License 2.0 | [SPDX 原文](https://spdx.org/licenses/OSL-2.0.html) |
| `OSL-2.1` | Open Software License 2.1 | [SPDX 原文](https://spdx.org/licenses/OSL-2.1.html) |
| `OSL-3.0` | Open Software License 3.0 | [SPDX 原文](https://spdx.org/licenses/OSL-3.0.html) |
| `PHP-3.0` | PHP License v3.0 | [SPDX 原文](https://spdx.org/licenses/PHP-3.0.html) |
| `PHP-3.01` | PHP License v3.01 | [SPDX 原文](https://spdx.org/licenses/PHP-3.01.html) |
| `PostgreSQL` | PostgreSQL License | [SPDX 原文](https://spdx.org/licenses/PostgreSQL.html) |
| `Python-2.0` | Python License 2.0 | [SPDX 原文](https://spdx.org/licenses/Python-2.0.html) |
| `Python-2.0.1` | Python License 2.0.1 | [SPDX 原文](https://spdx.org/licenses/Python-2.0.1.html) |
| `QPL-1.0` | Q Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/QPL-1.0.html) |
| `RPL-1.1` | Reciprocal Public License 1.1 | [SPDX 原文](https://spdx.org/licenses/RPL-1.1.html) |
| `RPL-1.5` | Reciprocal Public License 1.5 | [SPDX 原文](https://spdx.org/licenses/RPL-1.5.html) |
| `RPSL-1.0` | RealNetworks Public Source License v1.0 | [SPDX 原文](https://spdx.org/licenses/RPSL-1.0.html) |
| `RSCPL` | Ricoh Source Code Public License | [SPDX 原文](https://spdx.org/licenses/RSCPL.html) |
| `SimPL-2.0` | Simple Public License 2.0 | [SPDX 原文](https://spdx.org/licenses/SimPL-2.0.html) |
| `SISSL` | Sun Industry Standards Source License v1.1 | [SPDX 原文](https://spdx.org/licenses/SISSL.html) |
| `Sleepycat` | Sleepycat License | [SPDX 原文](https://spdx.org/licenses/Sleepycat.html) |
| `SPL-1.0` | Sun Public License v1.0 | [SPDX 原文](https://spdx.org/licenses/SPL-1.0.html) |
| `UCL-1.0` | Upstream Compatibility License v1.0 | [SPDX 原文](https://spdx.org/licenses/UCL-1.0.html) |
| `Unicode-3.0` | Unicode License v3 | [SPDX 原文](https://spdx.org/licenses/Unicode-3.0.html) |
| `Unicode-DFS-2016` | Unicode License Agreement - Data Files and Software (2016) | [SPDX 原文](https://spdx.org/licenses/Unicode-DFS-2016.html) |
| `Unlicense` | The Unlicense | [SPDX 原文](https://spdx.org/licenses/Unlicense.html) |
| `UPL-1.0` | Universal Permissive License v1.0 | [SPDX 原文](https://spdx.org/licenses/UPL-1.0.html) |
| `VSL-1.0` | Vovida Software License v1.0 | [SPDX 原文](https://spdx.org/licenses/VSL-1.0.html) |
| `W3C` | W3C Software Notice and License (2002-12-31) | [SPDX 原文](https://spdx.org/licenses/W3C.html) |
| `W3C-20150513` | W3C Software Notice and Document License (2015-05-13) | [SPDX 原文](https://spdx.org/licenses/W3C-20150513.html) |
| `Watcom-1.0` | Sybase Open Watcom Public License 1.0 | [SPDX 原文](https://spdx.org/licenses/Watcom-1.0.html) |
| `WordNet` | WordNet License | [SPDX 原文](https://spdx.org/licenses/WordNet.html) |
| `Xnet` | X.Net License | [SPDX 原文](https://spdx.org/licenses/Xnet.html) |
| `Zlib` | zlib License | [SPDX 原文](https://spdx.org/licenses/Zlib.html) |
| `ZPL-2.0` | Zope Public License 2.0 | [SPDX 原文](https://spdx.org/licenses/ZPL-2.0.html) |
| `ZPL-2.1` | Zope Public License 2.1 | [SPDX 原文](https://spdx.org/licenses/ZPL-2.1.html) |

## B. SPDX 标为 FSF 自由许可证的其余全部未废弃标识：46 条

这里的“其余”是相对于 A 表而言；仅指本次数据中具有对应标记的条目，不代表所有非 OSI 的商用许可证。

| SPDX 标识 | 许可证名称 | 条款 |
| --- | --- | --- |
| `Apache-1.0` | Apache License 1.0 | [SPDX 原文](https://spdx.org/licenses/Apache-1.0.html) |
| `BitTorrent-1.1` | BitTorrent Open Source License v1.1 | [SPDX 原文](https://spdx.org/licenses/BitTorrent-1.1.html) |
| `BSD-3-Clause-Clear` | BSD 3-Clause Clear License | [SPDX 原文](https://spdx.org/licenses/BSD-3-Clause-Clear.html) |
| `BSD-4-Clause` | BSD 4-Clause "Original" or "Old" License | [SPDX 原文](https://spdx.org/licenses/BSD-4-Clause.html) |
| `CC-BY-4.0` | Creative Commons Attribution 4.0 International | [SPDX 原文](https://spdx.org/licenses/CC-BY-4.0.html) |
| `CC-BY-SA-4.0` | Creative Commons Attribution Share Alike 4.0 International | [SPDX 原文](https://spdx.org/licenses/CC-BY-SA-4.0.html) |
| `CC0-1.0` | Creative Commons Zero v1.0 Universal | [SPDX 原文](https://spdx.org/licenses/CC0-1.0.html) |
| `CECILL-2.0` | CeCILL Free Software License Agreement v2.0 | [SPDX 原文](https://spdx.org/licenses/CECILL-2.0.html) |
| `CECILL-B` | CeCILL-B Free Software License Agreement | [SPDX 原文](https://spdx.org/licenses/CECILL-B.html) |
| `CECILL-C` | CeCILL-C Free Software License Agreement | [SPDX 原文](https://spdx.org/licenses/CECILL-C.html) |
| `ClArtistic` | Clarified Artistic License | [SPDX 原文](https://spdx.org/licenses/ClArtistic.html) |
| `Condor-1.1` | Condor Public License v1.1 | [SPDX 原文](https://spdx.org/licenses/Condor-1.1.html) |
| `FSFAP` | FSF All Permissive License | [SPDX 原文](https://spdx.org/licenses/FSFAP.html) |
| `FTL` | Freetype Project License | [SPDX 原文](https://spdx.org/licenses/FTL.html) |
| `GFDL-1.1-only` | GNU Free Documentation License v1.1 only | [SPDX 原文](https://spdx.org/licenses/GFDL-1.1-only.html) |
| `GFDL-1.1-or-later` | GNU Free Documentation License v1.1 or later | [SPDX 原文](https://spdx.org/licenses/GFDL-1.1-or-later.html) |
| `GFDL-1.2-only` | GNU Free Documentation License v1.2 only | [SPDX 原文](https://spdx.org/licenses/GFDL-1.2-only.html) |
| `GFDL-1.2-or-later` | GNU Free Documentation License v1.2 or later | [SPDX 原文](https://spdx.org/licenses/GFDL-1.2-or-later.html) |
| `GFDL-1.3-only` | GNU Free Documentation License v1.3 only | [SPDX 原文](https://spdx.org/licenses/GFDL-1.3-only.html) |
| `GFDL-1.3-or-later` | GNU Free Documentation License v1.3 or later | [SPDX 原文](https://spdx.org/licenses/GFDL-1.3-or-later.html) |
| `gnuplot` | gnuplot License | [SPDX 原文](https://spdx.org/licenses/gnuplot.html) |
| `IJG` | Independent JPEG Group License | [SPDX 原文](https://spdx.org/licenses/IJG.html) |
| `iMatix` | iMatix Standard Function Library Agreement | [SPDX 原文](https://spdx.org/licenses/iMatix.html) |
| `Imlib2` | Imlib2 License | [SPDX 原文](https://spdx.org/licenses/Imlib2.html) |
| `LPPL-1.2` | LaTeX Project Public License v1.2 | [SPDX 原文](https://spdx.org/licenses/LPPL-1.2.html) |
| `LPPL-1.3a` | LaTeX Project Public License v1.3a | [SPDX 原文](https://spdx.org/licenses/LPPL-1.3a.html) |
| `NOSL` | Netizen Open Source License | [SPDX 原文](https://spdx.org/licenses/NOSL.html) |
| `NPL-1.0` | Netscape Public License v1.0 | [SPDX 原文](https://spdx.org/licenses/NPL-1.0.html) |
| `NPL-1.1` | Netscape Public License v1.1 | [SPDX 原文](https://spdx.org/licenses/NPL-1.1.html) |
| `ODbL-1.0` | Open Data Commons Open Database License v1.0 | [SPDX 原文](https://spdx.org/licenses/ODbL-1.0.html) |
| `OFL-1.0` | SIL Open Font License 1.0 | [SPDX 原文](https://spdx.org/licenses/OFL-1.0.html) |
| `OLDAP-2.3` | Open LDAP Public License v2.3 | [SPDX 原文](https://spdx.org/licenses/OLDAP-2.3.html) |
| `OLDAP-2.7` | Open LDAP Public License v2.7 | [SPDX 原文](https://spdx.org/licenses/OLDAP-2.7.html) |
| `OpenSSL` | OpenSSL License | [SPDX 原文](https://spdx.org/licenses/OpenSSL.html) |
| `OSL-1.1` | Open Software License 1.1 | [SPDX 原文](https://spdx.org/licenses/OSL-1.1.html) |
| `Ruby` | Ruby License | [SPDX 原文](https://spdx.org/licenses/Ruby.html) |
| `SGI-B-2.0` | SGI Free Software License B v2.0 | [SPDX 原文](https://spdx.org/licenses/SGI-B-2.0.html) |
| `SMLNJ` | Standard ML of New Jersey License | [SPDX 原文](https://spdx.org/licenses/SMLNJ.html) |
| `Vim` | Vim License | [SPDX 原文](https://spdx.org/licenses/Vim.html) |
| `WTFPL` | Do What The F*ck You Want To Public License | [SPDX 原文](https://spdx.org/licenses/WTFPL.html) |
| `X11` | X11 License | [SPDX 原文](https://spdx.org/licenses/X11.html) |
| `XFree86-1.1` | XFree86 License 1.1 | [SPDX 原文](https://spdx.org/licenses/XFree86-1.1.html) |
| `xinetd` | xinetd License | [SPDX 原文](https://spdx.org/licenses/xinetd.html) |
| `YPL-1.1` | Yahoo! Public License v1.1 | [SPDX 原文](https://spdx.org/licenses/YPL-1.1.html) |
| `Zend-2.0` | Zend License v2.0 | [SPDX 原文](https://spdx.org/licenses/Zend-2.0.html) |
| `Zimbra-1.3` | Zimbra Public License v1.3 | [SPDX 原文](https://spdx.org/licenses/Zimbra-1.3.html) |

## C. 单独核对的补充授权：3 条

| SPDX 标识 | 适用范围 | 商用边界与官方条款 |
| --- | --- | --- |
| `CC-BY-ND-4.0` | 内容 | 可商业分享未改编作品；不得依据该授权分享改编材料。[CC 官方说明](https://creativecommons.org/licenses/by-nd/4.0/) |
| `ODC-By-1.0` | 数据库 | 在署名等条件下允许数据库使用、修改、分发等，包括商业用途；数据库中的单项内容可能需其他授权。[官方条款](https://opendatacommons.org/licenses/by/1-0/) |
| `PDDL-1.0` | 数据库及明确纳入声明的内容 | 公有领域奉献及后备许可，允许相应范围的商业使用；不能自动覆盖第三方权利。[官方条款](https://opendatacommons.org/licenses/pddl/1-0/) |

## 不要误判的几类情况

| 情况 | 商用判断 | gate 的建议行为 |
| --- | --- | --- |
| `CC-BY-NC-*`, `CC-BY-NC-SA-*`, `CC-BY-NC-ND-*` | 该公共许可没有授予商业用途的许可 | 商业生产流程拒绝此授权路径；若有独立商业授权，单独核验 |
| 自定义 `research-only`／`non-commercial` 条款 | 根据具体条文限制用途 | 不因项目自称 open source 就放行 |
| 未找到授权、`NOASSERTION`、GitHub 识别为 `OTHER` | 未知；不能证明商用获准，`OTHER` 本身也不代表禁止商用 | 查 LICENSE、文件头、子目录说明或另行授权，未解决前不自动通过 |
| `BUSL-1.1` | Business Source License；生产用途受 Additional Use Grant、Change Date、Change License 等影响 | 审查具体版本与参数，不能按名字直接准入 |
| `Elastic-2.0` | 允许多种商业使用，但限制向第三方提供特定托管／管理服务等行为 | 按拟议使用方式审查 |
| `BSL-1.0` | Boost Software License，允许商用 | 不要与 `BUSL-1.1` 混淆 |
| `MIT OR GPL-3.0-only` | 对实际具有该可选授权的同一内容，可以选择一个许可路径 | 记录实际选择的分支 |
| `MIT AND GPL-3.0-only` | 两组许可要求都需考虑 | 不能只挑 MIT 放行，需核对适用范围和兼容性 |
| `GPL-2.0-only WITH Classpath-exception-2.0` 等 | 例外条款会改变特定义务 | 将许可及例外作为完整表达式解析 |
| MIT 仓库中的第三方数据、论文、图片或模型权重 | 根目录的软件许可不当然覆盖这些资产 | 独立记录每类资产的许可证据与适用范围 |

依据：[CC 许可证说明](https://creativecommons.org/cc-licenses/)、[GitHub 对无许可证仓库的说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)、[BUSL 1.1 条款](https://spdx.org/licenses/BUSL-1.1.html)、[Elastic 2.0 条款](https://spdx.org/licenses/Elastic-2.0.html)、[SPDX 许可表达式](https://spdx.github.io/spdx-spec/v2.3/SPDX-license-expressions/)。

## license gate 的最小设计建议

先保存事实与证据，再由明确的项目政策作出准入决定。以下是建议字段，不代表已经存在于你的仓库。

| 信息 | 建议字段 | 用途 |
| --- | --- | --- |
| 具体授权 | `license_expression` | 记录完整 SPDX 表达式或自定义许可证引用 |
| 证据 | `evidence_paths`, `source_urls`, `commit_sha` | 能回到实际检查的仓库版本、条款与声明 |
| 适用资产 | `asset_scope` | 区分源码、依赖、数据、论文、权重等 |
| 商业使用结论 | `commercial_use_status` | `allowed / conditional / prohibited / unknown`；不与准入决定混用 |
| 实际计划 | `intended_uses` | 如内部执行、修改、代码分发、镜像交付、网络服务、训练材料分发 |
| 尚需履行的条件 | `obligations`, `unresolved_issues` | 署名、保留许可、修改说明、源码提供、share-alike 等 |
| 项目准入决定 | `decision`, `reason` | `allow / review / reject`；说明为什么当前用途能通过或不能通过 |

建议初版先给 MIT、Apache-2.0、BSD-2-Clause、BSD-3-Clause、ISC 等高频许可证建立明确的义务处理规则；其他条目保留为可商用候选，逐步扩大自动处理范围。copyleft 条目进入 review 可以是项目降低交付复杂度的选择，但理由不应写成“不可商用”。

对 paper2ale-anon，分别核验：母仓库代码、会携带／分发的依赖和镜像、实际复用的论文内容、数据与权重、轨迹中复制的代码片段。第一次 gate 可以明确记录尚未发现或尚未核实的资产；复现阶段新下载的资源与最终打包范围确定后，需要更新对应授权结论。

AI 训练、轨迹与模型产物不应仅凭一个软件许可证名得出“全部允许”或“全部受 copyleft 约束”的结论。判定重点是实际复制、修改、传播了什么，以及许可覆盖的权利和具体义务。以 AGPL 为例，其条文明确把运行输出是否受许可约束与输出是否构成受覆盖作品联系起来，而不是把所有输出自动纳入。[AGPL 第 2 条](https://opensource.org/license/agpl-3.0)
