import json
from deepdiff import DeepDiff

class NetlistDiffer:
    def __init__(self):
        pass

    def _flatten_netlist(self, raw_json: dict) -> dict:
        """
        將「逐頁」的 Netlist 轉換為「全域」的字典結構
        並加入防禦性設計，避免 LLM 輸出的非標準格式導致程式崩潰
        """
        global_netlist = {
            "components": {},
            "nets": {},
            "power_rails": {}
        }
        
        pages = raw_json.get("pages", {})
        if not isinstance(pages, dict):
            return global_netlist
        
        for page_name, content in pages.items():
            if not isinstance(content, dict):
                continue

            # 1. 處理 Components
            components = content.get("components", [])
            if isinstance(components, list):
                for comp in components:
                    if isinstance(comp, dict):  # 防呆：確保是字典
                        comp_id = comp.get("designator") or comp.get("id")
                        if comp_id:
                            global_netlist["components"][comp_id] = comp
                    
            # 2. 處理 Nets
            nets = content.get("nets", [])
            if isinstance(nets, list):
                for net in nets:
                    if isinstance(net, dict):  # 防呆：確保是字典
                        net_name = net.get("name")
                        if net_name:
                            if net_name not in global_netlist["nets"]:
                                global_netlist["nets"][net_name] = []
                            
                            existing_conns = set(global_netlist["nets"][net_name])
                            conns = net.get("connections", [])
                            # 確保 connections 是 list
                            if isinstance(conns, list): 
                                new_conns = set([str(c) for c in conns]) # 強制轉字串避免 Hash Error
                                global_netlist["nets"][net_name] = list(existing_conns | new_conns)
                    
            # 3. 處理 Power Rails
            power_rails = content.get("power_rails", [])
            if isinstance(power_rails, list):
                for power in power_rails:
                    # 如果 LLM 乖乖回傳字典
                    if isinstance(power, dict):
                        pwr_name = power.get("name")
                        if pwr_name:
                            if pwr_name not in global_netlist["power_rails"]:
                                global_netlist["power_rails"][pwr_name] = []
                            
                            existing_conns = set(global_netlist["power_rails"][pwr_name])
                            conns = power.get("connections", [])
                            if isinstance(conns, list):
                                new_conns = set([str(c) for c in conns])
                                global_netlist["power_rails"][pwr_name] = list(existing_conns | new_conns)
                                
                    # 如果 LLM 發瘋只回傳了字串 (e.g. "NVCC_AON")
                    elif isinstance(power, str):
                        if power not in global_netlist["power_rails"]:
                            global_netlist["power_rails"][power] = []

        return global_netlist

    def compare(self, evk_json_path: str, wnc_json_path: str, output_path: str):
        """比對兩份 Netlist 並產出差異報告"""
        print("🔍 開始合併並比對 EVK 與 WNC 的全域電路拓樸...")
        
        # 讀取 JSON
        with open(evk_json_path, 'r', encoding='utf-8') as f:
            evk_raw = json.load(f)
        with open(wnc_json_path, 'r', encoding='utf-8') as f:
            wnc_raw = json.load(f)
            
        # 扁平化處理
        evk_global = self._flatten_netlist(evk_raw)
        wnc_global = self._flatten_netlist(wnc_raw)
        
        # 使用 DeepDiff 進行比對 (忽略順序差異)
        diff = DeepDiff(evk_global, wnc_global, ignore_order=True, verbose_level=2)
        
        # 將 DeepDiff 物件轉為標準 JSON 格式字串並解析回 dict
        diff_json = json.loads(diff.to_json())
        
        # 儲存差異報告
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(diff_json, f, indent=4, ensure_ascii=False)
            
        print(f"✅ 比對完成！差異報告已儲存至：{output_path}")
        return diff_json