# MIMX93 EVKB ↔ WNC EVKB：改名但功能相同的元件／Net 對應

## 判讀方式與可信度

- **已證實（A）**：同一功能 IC，或相同 pin 位置接到相同／已對應訊號；多個訊號與功能區段交叉驗證。
- **高可信（B）**：兩端 net 均可由已錨定 IC 的相同 pin 或完整兩端拓撲對應；電阻值／元件類別一致（允許 WNC 值欄含封裝、精度或 DNP 字尾）。
- **候選（C）**：功能位置／兩端拓撲相同，但值或裝配狀態已變更；**不等於 BOM 完全相同**。
- **不做一對一配對**：兩端為 `GND + 共用電源 rail` 的去耦電容。此種網路有多顆同類元件，netlist 沒有位置座標或唯一串聯節點，任何一對一 refdes 指派都會產生任意配對，故只列為等價群組。

> 原始 diff report 僅找到 9 個「名稱不同但共用相同 net」的 resistor；本報告再以 U1/U600、U2/U1200、U3/U1400、U4/U500 的相同 pin 對應作錨點，沿連接拓撲展開。已排除明顯不合理的推論（例如把 MIPI_REXT 對應為 GND）。

---

## 1. 功能核心元件：已證實（A）

| Baseline | WNC | 功能 | 證據 |
|---|---|---|---|
| **U1** `MIMX9352AVTXMAA` | **U600** `PIMX9352AVTXMAB_BGA306P` | i.MX93 SoC | 同為 306-pin i.MX93；DDR、eMMC、PMIC request、USB、I2C 等大量相同 ball/pin 連接。例：B19 `ADC_IN0→ADC_0`、A14 `USB1_D_N→USB1_N`、B14 `USB1_D_P→USB1_P`、D20/I2C2_SCL、D21/I2C2_SDA。 |
| **U2** `MT53E1G16D1FW-046` | **U1200** `MT53E1G16D1ZW-046` | LPDDR4/4X SDRAM | 同為 200-ball Micron LPDDR4/4X；同 ball 的 DRAM data/address/clock/CS/DQS 連接一致，例如 F4 `DRAM_DATA0_A`、J8/J9 `DRAM_CLKA_P/N`、H4 `DRAM_NCS0_A`。料號 suffix 不同。 |
| **U3** `MTFC16GAPALGT-AAT` | **U1400** `MTFC32GBCAQTC-IT` | eMMC | 同為 153-ball eMMC；SD1_DATA0…7、CMD、CLK、STROBE 的 ball 完整對應。WNC 容量／料號不同，但功能與介面相同。 |
| **U4** `PCA9452` | **U500** `PCA9452AHNMP_QFN56P` | i.MX PMIC | 同為 PCA9452、57 pin；pin 7 `PMIC_32K_OUT`、13 `PMIC_NINT`、9 `POR_B`、25/26 I2C、29 `SD2_VSEL`、52 DDR 1.1 V rail 均對應。 |
| **Y1** `24 MHZ` | **Y600** `24M_X3.2X2.5` | 24 MHz 晶體 | 晶體兩端均接同一 SoC crystal domain `XTALI_24M/XTALO_24M`，其餘兩 pin 為 GND；封裝描述不同。 |

## 2. 兩端拓撲唯一的離散元件

### 2.1 已證實／高可信（A/B）

| Baseline | WNC | 類別／功能 | 兩端 net 證據 |
|---|---|---|---|
| R9 `10K` | R1001 `10K` | DRAM reset pull | `DRAM_NRESET ↔ GND` |
| R15 `0` | R1202 `0` | DDR ODT strap | `LPD4/X_VDD2_1V1 ↔ ODT_CA_A` |
| R17 `240` | R1204 `240_1%` | DDR ZQ0 reference | `LPD4/X_VDDQ_0V6 ↔ DRAM_ZQ0` |
| R34 `0` | R604 `0` | PMIC/SoC reset link | `POR_B ↔ MX_POR_B` |
| R35 `100K` | R605 `100K_1%` | PMIC_ON_REQ pull-down | `NVCC_BBSM_1V8 ↔ PMIC_ON_REQ` |
| R36 `100K` | R606 `100K_1%` | PMIC_STBY_REQ pull-down | `GND ↔ PMIC_STBY_REQ` |
| R37 `0` | R607 `0` | 32 kHz clock series link | `PMIC_32K_OUT ↔ XTALI_32K/N10952944` |
| R41 `10K` | R612 `10K` | CLKIN1 pull-down | `CLKIN1 ↔ GND`；WNC 端為 `N457492` |
| R42 `10K` | R611 `10K` | CLKIN2 pull-down | `CLKIN2 ↔ GND`；WNC 端為 `N457511` |
| R49 `100K` | R708 `100K_1%` | BOOT_MODE0 strap | `GND ↔ BOOT_MODE0_UART1_TXD` |
| R50 `100K` | R709 `100K_1%` | BOOT_MODE1 strap | `GND ↔ BOOT_MODE1_UART2_TXD` |
| R51 `100K` | R711 `100K_1%` | BOOT_MODE2 strap | `GND ↔ BOOT_MODE2_SAI1_TXFS` |
| R52 `100K` | R712 `100K_1%` | BOOT_MODE3 strap | `GND ↔ BOOT_MODE3_SAI1_TXD0` |
| R76 `0` | R509 `0` | SD2 reset link | `SD2_NRST ↔ PMIC internal net`（WNC `N3219022`） |
| R79 `0` | R505 `0` | PMIC_ON_REQ series link | 同名 `PMIC_ON_REQ` 共用網路；既有 diff report 的 Jaccard=1.0 證據。 |
| R80 `0` | R504 `0` | PMIC_STBY_REQ series link | 同名 `PMIC_STBY_REQ` 共用網路；既有 diff report 的 Jaccard=1.0 證據。 |
| R82 `0` | R514 `0` | watchdog link | `WDOG_B ↔ PMIC internal net`（WNC `N3192768`） |
| R83 `0` | R503 `0` | I2C2-SCL series link | 同名 `I2C2_SCL` 共用網路；既有 diff report 的 Jaccard=1.0 證據。 |
| R84 `0` | R502 `0` | I2C2-SDA series link | 同名 `I2C2_SDA` 共用網路；既有 diff report 的 Jaccard=1.0 證據。 |
| R101 `240` | R1203 `240_1%` | DDR ZQ1 reference | `LPD4/X_VDDQ_0V6 ↔ DRAM_ZQ1` |
| L6 `0.47UH` | L505 `0.47UH/3A` | PMIC BUCK4 output inductor | PMIC pin 21 output：`VDD_BUCK4_3V3 → VDD_3V3` |
| L7 `0.47UH` | L504 `0.47UH/3A` | PMIC BUCK5 output inductor | PMIC pin 14 output：`VDD_BUCK5_1V8 → VDD_1V8` |
| L8 `0.47UH` | L500 `0.47UH/3A` | PMIC BUCK6/DDR output inductor | PMIC pin 52 output：`VDD_BUCK6_1V1 → LPD4/X_VDD2_1V1` |

### 2.2 功能位置相同、但設計值／DNP 已不同（C）

| Baseline | WNC | 證據與限制 |
|---|---|---|
| R8 `150` | R1000 `DNP_150_1%` | 兩端均為 `DRAM_CLKA_P ↔ DRAM_CLKA_N`；WNC 不裝。 |
| R12 `10K` | R1200 `DNP_10K` | `DRAM_CKE0_A ↔ GND`；WNC 不裝。 |
| R13 `10K` | R1201 `DNP_10K` | `DRAM_CKE1_A ↔ GND`；WNC 不裝。 |
| R30 `100K` | R600 `DNP_100K_1%` | `NVCC_BBSM_1V8 ↔ PMIC_ON_REQ`；WNC 不裝。 |
| R77 `100K` | R508 `DNP_100K_1%` | `NVCC_BBSM_1V8 ↔ PMIC internal net`（`N1195115→N3234422`）；WNC 不裝。 |
| R93 `1M` | R518 `DNP_1M` | 32 kHz crystal feedback：`XIN_32K↔XOUT_32K` 對應 `XTAL_IN↔XTAL_OUT`；WNC 不裝。 |
| R102 `0` | R1206 `DNP_0` | `DRAM_NRESET ↔ DDR local net`（`N3164662→N15550286`）；WNC 不裝。 |
| R10 `120` | R1002 `120_1%` | `DRAM_ZN ↔ GND`，功能相同且值一致。 |

## 3. 去耦／濾波電容：可證實為**等價功能群組**，但不可安全一對一

下列群組的所有列出元件均連到相同功能 rail 與 GND；WNC 的數量、容值或 rail 合併與基準不同。因此可認定為相同的去耦功能，**不可據此宣稱特定 Cx 必然對應某一 Cy**。

| 功能 rail（Baseline → WNC） | Baseline 群組 | WNC 群組 | 觀察 |
|---|---|---|---|
| DDR core `LPD4/X_VDD2` / `LPD4/X_VDD2_1V1` | C23–C30、C51–C58 | C1120–C1126、C1304–C1307、C1310–C1313 | 都是 DDR 1.1 V 去耦；數量／容值配置不同。 |
| DDR I/O `LPD4/X_VDDQ` / `LPD4/X_VDDQ_0V6` | C39–C43、C59–C66 | C1135–C1137、C1314–C1321 | 都是 LPDDR VDDQ 去耦；WNC 明確命名 0.6 V。 |
| SoC 0.85 V `VDD_SOC_0V85` | C2–C4、C7–C10、C13–C14 | C1104、C1107–C1110 | 都接 U1/U600 的 0.85 V supply balls。 |
| SoC analog 1.8 V `VDD_ANA_1V8 → VDD_1V8` | C31–C38 | C1101–C1102、C1129–C1134 | WNC 把多個 1.8 V domains 合併為 `VDD_1V8`，不可逐顆配對。 |
| SoC analog 0.8 V `VDD_ANA_0V8` | C19–C22 | C1115–C1118/1119 | 同一 SoC rail 去耦，WNC 配置不同。 |
| eMMC rails `EMMC_VDDIM→VDDI`、`VDD_1V8`、`VDD_3V3` | C75–C79、C101、C113、C122 | C1402–C1410 | 同接 U3/U1400 的 eMMC supply balls；容量配置不同。 |
| PMIC input `VSYS_5V0` | C80、C83、C86、C91、C95、C97、C100、C102、C111–C112 | C401、C517、C518、C520–C524 | 都接 U4/U500 的 VSYS input pins；多顆並聯，沒有唯一身分。 |

## 4. 改名但同功能的 Net（已排除完全同名者）

### 4.1 高可信訊號改名（由 U1↔U600 的**相同 ball/pin**直接證實）

| Baseline net | WNC net | U1/U600 pin | 功能 |
|---|---|---:|---|
| `ADC_IN0` | `ADC_0` | B19 | ADC input 0 |
| `USB1_D_N` | `USB1_N` | A14 | USB1 D− |
| `USB1_D_P` | `USB1_P` | B14 | USB1 D+ |
| `JTAG_TCK` | `IMX_JTAG_TCK` | Y1 | JTAG clock |
| `JTAG_TMS` | `IMX_JTAG_TMS` | W2 | JTAG mode select |
| `JTAG_TDI` | `IMX_JTAG_TDI` | W1 | JTAG data in |
| `JTAG_TDO` | `IMX_JTAG_TDO` | Y2 | JTAG data out |
| `GPIO_IO04` | `UART_TX_W` | L17 | UART TX mux function |
| `GPIO_IO05` | `UART_RX_W` | L18 | UART RX mux function |
| `GPIO_IO06` | `UART_CTS_W` | L20 | UART CTS mux function |
| `GPIO_IO07` | `UART_RTS_W` | L21 | UART RTS mux function |
| `GPIO_IO14` | `UART3_TX` | P20 | UART3 TX mux function |
| `GPIO_IO15` | `UART3_RX` | P21 | UART3 RX mux function |
| `GPIO_IO03` | `WL_WAKE_OUT` | K21 | WLAN wake |
| `GPIO_IO02` | `BT_WAKE_OUT` | K20 | Bluetooth wake |
| `GPIO_IO12` | `SDIO_DEV_WAKE` | N20 | SDIO device wake |
| `GPIO_IO13` | `SDIO_HOST_WAKE` | N21 | SDIO host wake |
| `GPIO_IO28` | `WIFI_3V3_EN` | W20 | Wi-Fi 3.3 V enable |
| `GPIO_IO29` | `WIFI_1V8_EN` | Y21 | Wi-Fi 1.8 V enable |
| `GPIO_IO09` | `HW_ID0` | M21 | hardware-ID strap 0 |
| `GPIO_IO10` | `HW_ID1` | N17 | hardware-ID strap 1 |
| `GPIO_IO11` | `HW_ID2` | N18 | hardware-ID strap 2 |
| `GPIO_IO16` | `PCM_CLK` | R21 | PCM clock |
| `GPIO_IO17` | `SWCFG_1` | R20 | GPIO muxed as switch-config 1 |
| `GPIO_IO18` | `SWCFG_2` | R18 | GPIO muxed as switch-config 2 |
| `GPIO_IO19` | `PCM_DOUT` | R17 | PCM data out |
| `GPIO_IO20` | `PCM_DIN` | T20 | PCM data in |
| `GPIO_IO21` | `SWCFG_3` | T21 | GPIO muxed as switch-config 3 |
| `GPIO_IO22` | `SWCFG_4` | U18 | GPIO muxed as switch-config 4 |
| `GPIO_IO23` | `SWCFG_5` | U20 | GPIO muxed as switch-config 5 |
| `GPIO_IO24` | `SWCFG_6` | U21 | GPIO muxed as switch-config 6 |
| `GPIO_IO25` | `SWCFG_7` | V21 | GPIO muxed as switch-config 7 |
| `GPIO_IO27` | `SWCFG_8` | W21 | GPIO muxed as switch-config 8 |
| `PDM_CLK` | `GPIO1_8` | G17 | PDM clock pin被 WNC 以 GPIO 名稱表達 |
| `PDM_DATA0` | `GPIO1_9` | J17 | PDM data 0 pin被 WNC 以 GPIO 名稱表達 |
| `PDM_DATA1` | `GPIO1_10` | G18 | PDM data 1 pin被 WNC 以 GPIO 名稱表達 |
| `SD2_NCD` | `SD2_CD_B` | Y17 | SD2 card-detect（active low） |

### 4.2 電源／時鐘／記憶體域改名（同功能，但 WNC 有 rail 合併）

| Baseline net | WNC net | 直接證據與注意事項 |
|---|---|---|
| `LPD4/X_VDD1` | `VDD_1V8` | U2/U1200 的相同 VDD1 balls；WNC 將 rail 命名為通用 1.8 V。 |
| `LPD4/X_VDD2`、`VDD_BUCK6_1V1` | `LPD4/X_VDD2_1V1` | U2/U1200 VDD2 balls、U4/U500 pin 52與 L8/L500 都交叉證實。 |
| `LPD4/X_VDDQ` | `LPD4/X_VDDQ_0V6` | U2/U1200 VDDQ balls完整對應。 |
| `EMMC_VDDIM` | `VDDI` | U3/U1400 pin C2 同一 eMMC I/O rail。 |
| `VDD_LDO4_0V8` | `VDD_ANA_0V8` | U4/U500 pin 1 及 SoC analog 0.8 V decoupling。 |
| `VDD_LDO1_1V8` | `NVCC_BBSM_1V8` | U4/U500 pin 3。 |
| `VDD_LDO5_1V8_3V3` | `NVCC_SD2_1V8` | U4/U500 pin 55；WNC 名稱明確為 1.8 V。 |
| `VDD_BUCK4_3V3` | `VDD_3V3` | U4/U500 pin 21、L6/L505。 |
| `VDD_BUCK5_1V8` | `VDD_1V8` | U4/U500 pin 14、L7/L504；此為 rail 合併，不能反推所有 Baseline 1.8 V net 都是一一對應。 |
| `VDD_LDSW_3V3` | `SW_3V3` | U4/U500 pin 23。 |
| `XIN_32K` / `XOUT_32K` | `XTAL_IN` / `XTAL_OUT` | U4/U500 pin 10/11，且 R93/R518 的晶體 feedback 連接一致。 |
| `XTALI_32K` / `XTALO_32K` | `N10952944` / `N168453430` | U1/U600 pin E16/D16；WNC 使用自動 net 名稱，功能由 R37/R607 與 PMIC_32K_OUT 證實。 |

## 5. 明確不納入「同功能改名」的項目

- 原理圖存在 WNC 特有的 Wi-Fi power switch、battery charger、RF connector 等新增功能；沒有 baseline 對等元件，不列為改名。
- `MIPI_REXT → GND` 這類由只看單一 pin 所產生、且與訊號功能矛盾的機械式候選已排除。
- 兩端都是 `GND + 大型共用 rail` 的 C 元件不做個別配對；這是避免任意配對與假陽性的必要限制。
