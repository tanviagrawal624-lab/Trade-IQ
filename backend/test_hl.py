import requests

data = {
    "filename": "p_o_1.png",
    "search_terms": ["120000"]
}
res = requests.post("http://localhost:8000/api/document-highlight", json=data)
import json
print(json.dumps(res.json().get("highlights", []), indent=2))
