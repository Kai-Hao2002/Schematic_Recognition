import os
from config import Config
from src.phase2_diff.differ import NetlistDiffer

def main():
    evk_path = os.path.join(Config.OUTPUT_DIR, "official_evk_netlist.json")
    wnc_path = os.path.join(Config.OUTPUT_DIR, "wnc_evk_netlist.json")
    diff_output = os.path.join(Config.OUTPUT_DIR, "hw_diff_report.json")
    
    if not os.path.exists(evk_path) or not os.path.exists(wnc_path):
        print("❌ 找不到 Netlist 檔案，請確認檔名與路徑是否正確。")
        return

    differ = NetlistDiffer()
    differ.compare(evk_path, wnc_path, diff_output)

if __name__ == "__main__":
    main()