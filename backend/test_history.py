from playwright.sync_api import sync_playwright

def run():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto('http://localhost:8000/')
        
        # Check initial history state
        page.evaluate("console.log('History length: ' + getHistory().length)")
        
        # Simulate a fake analysis result to save to history
        fake_data = {
            "lane": "GREEN",
            "risk_score": 0.1,
            "confidence_score": 0.9,
            "documents": [{"filename": "test.pdf", "type": "INVOICE", "fields": {"beneficiary": "Test Corp"}}],
            "discrepancies_detailed": [],
            "summary": {"documents": 1, "total_findings": 0}
        }
        page.evaluate(f"saveAnalysisToHistory({fake_data})")
        
        # Check history length again
        length = page.evaluate("getHistory().length")
        print(f"History length after save: {length}")
        
        # Check if the list renders
        page.click("#nav-history")
        page.wait_for_selector(".history-card")
        cards = page.locator(".history-card").count()
        print(f"History cards rendered: {cards}")
        
        # Get the HTML of the first card to see if there are issues
        card_html = page.locator(".history-card").first.inner_html()
        print("Card HTML:", card_html)
        
        # Click view details
        page.click(".history-card .btn-view")
        
        # Verify it switches to dashboard
        is_dashboard_visible = page.evaluate("document.getElementById('view-dashboard').style.display !== 'none'")
        print(f"Dashboard visible after view: {is_dashboard_visible}")
        
        # Verify risk score matches
        risk_score = page.locator("#risk").inner_text()
        print(f"Risk score displayed: {risk_score}")

        browser.close()

try:
    run()
except Exception as e:
    print(f"Error: {e}")
