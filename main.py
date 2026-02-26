import os
import time
import json
import speech_recognition as sr
import google.generativeai as genai
from playwright.sync_api import sync_playwright

# --- 1. VISUAL TAGGING JAVASCRIPT PAYLOAD ---
# --- 1. VISUAL TAGGING JAVASCRIPT PAYLOAD ---
mark_elements_js = """
(() => {
    console.log("Starting SoM tagging...");
    document.querySelectorAll('.som-marker-box').forEach(el => el.remove());

    const interactiveSelectors = [
        'button', 'a', 'input', 'select', 'textarea', 
        '[role="button"]', '[role="link"]', '[role="checkbox"]', '[role="menuitem"]',
        '[tabindex]:not([tabindex="-1"])'
    ].join(', ');

    let elements = Array.from(document.querySelectorAll(interactiveSelectors));
    console.log(`Found ${elements.length} raw interactive elements.`);
    
    let interactableData = [];
    let counter = 1;

    elements.forEach((el) => {
        const rect = el.getBoundingClientRect();
        if (rect.width < 5 || rect.height < 5) return;
        if (rect.bottom < 0 || rect.top > window.innerHeight || rect.right < 0 || rect.left > window.innerWidth) return;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return;

        const uniqueAttribute = 'som-target-' + counter;
        el.setAttribute('data-som-id', uniqueAttribute);

        const box = document.createElement('div');
        box.className = 'som-marker-box';
        box.style.position = 'fixed'; 
        box.style.top = rect.top + 'px';
        box.style.left = rect.left + 'px';
        box.style.width = rect.width + 'px';
        box.style.height = rect.height + 'px';
        box.style.border = '2px solid #FF0000'; 
        box.style.backgroundColor = 'rgba(255, 0, 0, 0.1)'; 
        box.style.pointerEvents = 'none'; 
        box.style.zIndex = '2147483647'; 

        const label = document.createElement('div');
        label.textContent = counter;
        label.style.position = 'absolute';
        label.style.top = '-14px';
        label.style.left = '-2px';
        label.style.backgroundColor = '#FF0000';
        label.style.color = 'white';
        label.style.fontSize = '12px';
        label.style.fontWeight = 'bold';
        label.style.padding = '2px 4px';
        label.style.borderRadius = '2px';
        label.style.pointerEvents = 'none';

        box.appendChild(label);
        document.body.appendChild(box);

        let cleanText = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || '').substring(0, 60).replace(/\\n/g, ' ').trim();
        
        interactableData.push({
            target_id: counter,
            dom_attribute: uniqueAttribute,
            text: cleanText,
            tag: el.tagName.toLowerCase()
        });

        counter++;
    });
    
    console.log(`Created ${interactableData.length} visual markers.`);
    return interactableData;
})();
"""

# --- 2. SETUP GEMINI ---
# Ensure your .env file is loaded or your API key is directly set
# Using the key provided by the user
genai.configure(api_key=os.environ.get("GEMINI_API_KEY", "AIzaSyBD1Dv67s-TNLHgf_YBwSeHPwIHuAxeQlw"))

# We will use Flash for speed, but you may need Pro later for complex reasoning
# Fallback logic for model selection
available_models = []
try:
    for m in genai.list_models():
        if 'generateContent' in m.supported_generation_methods:
            available_models.append(m.name)
except:
    pass

model_name = 'gemini-1.5-flash'
fallback_candidates = [
    'gemini-flash-latest',
    'gemini-1.5-flash-latest',
    'gemini-pro-latest',
    'gemini-1.5-pro',
    'gemini-pro',
    'gemini-flash'
]

# Check if preferred model is available, else try fallbacks
if 'models/' + model_name not in available_models and model_name not in available_models:
   for fallback in fallback_candidates:
       match = next((m for m in available_models if fallback in m), None)
       if match:
           model_name = fallback
           break

print(f"Using model: {model_name}")
model = genai.GenerativeModel(model_name)

# --- 3. THE UNIVERSAL AGENT LOGIC ---
def run_universal_agent(start_url, user_goal):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()  # Fixed: Define page before using it
        
        # Subscribe to console logs to debug JS
        page.on("console", lambda msg: print(f"BROWSER LOG: {msg.text}"))
        
        try:
            page.goto(start_url)
            page.wait_for_load_state("domcontentloaded") # Wait for DOM
        except Exception as e:
            print(f"Error navigating to {start_url}: {e}")
            return
            
        print(f"Goal: {user_goal}")
        
        for step in range(10):
            print(f"\n--- Step {step + 1} ---")
            
            try:
                time.sleep(2) 
                
                # INJECT VISUAL TAGS
                try:
                    element_map_data = page.evaluate(mark_elements_js)
                    print(f"Tagged {len(element_map_data)} interactive elements on screen.")
                except Exception as e:
                    print(f"Error executing JS: {e}")
                    element_map_data = []
                
                # TAKE SCREENSHOT
                screenshot_path = f"state_step_{step}.png"
                page.screenshot(path=screenshot_path)
                
                # FORMULATE PROMPT
                prompt = f"""
                You are a Universal Web Navigator. 
                Your overarching goal is: "{user_goal}"
                
                Look at the provided screenshot. All interactive elements have a numbered box.
                Analyze the screen and determine the single next best action to take to progress toward the goal.
                
                You MUST respond in strict JSON format matching this schema:
                {{
                    "thought": "Brief explanation of what you see and why you are taking this action",
                    "action": "click" | "type" | "done",
                    "target_id": <int> (The number in the box you want to interact with, or null if done),
                    "text_to_type": "<string>" (Only if action is 'type')
                }}
                """
                
                # CALL GEMINI WITH RETRY LOGIC
                max_retries = 3
                retry_delay = 5
                response = None
                
                for attempt in range(max_retries):
                    try:
                        img = genai.upload_file(screenshot_path)
                        response = model.generate_content([prompt, img])
                        break # Success
                    except Exception as e:
                        if "429" in str(e):
                            print(f"Hit rate limit (429). Waiting {retry_delay} seconds before retry {attempt + 1}/{max_retries}...")
                            time.sleep(retry_delay)
                            retry_delay *= 2 # Exponential backoff
                        else:
                            raise e # Re-raise other errors
                
                if not response:
                    print("Failed to get response from Gemini after retries.")
                    continue

                # PARSE JSON & EXECUTE ACTION
                response_text = response.text.strip()
                # Clean up markdown styling
                if response_text.startswith("```json"):
                    response_text = response_text[7:]
                if response_text.startswith("```"):
                     response_text = response_text[3:]
                if response_text.endswith("```"):
                    response_text = response_text[:-3]

                # Defensive JSON cleaning
                if "{" not in response_text: 
                    print(f"Raw response not valid JSON: {response_text}")
                    continue
                    
                json_start = response_text.find("{")
                json_end = response_text.rfind("}") + 1
                try:
                    decision = json.loads(response_text[json_start:json_end])
                except json.JSONDecodeError:
                    print(f"Failed to decode JSON: {response_text}")
                    continue

                print(f"Agent Thought: {decision.get('thought')}")
                
                if decision.get("action") == "done":
                    print("Goal achieved!")
                    break
                    
                target_id = decision.get("target_id")
                target_element = next((item for item in element_map_data if item["target_id"] == target_id), None)
                
                if target_element:
                    dom_attribute = target_element['dom_attribute']
                    dom_selector = f"[data-som-id='{dom_attribute}']"
                    print(f"Executing {decision.get('action')} on element [{target_id}] ({target_element.get('text')})")
                    
                    if decision.get("action") == "click":
                        page.click(dom_selector)
                    elif decision.get("action") == "type":
                        text_to_type = decision.get("text_to_type", "")
                        # Clear field before typing
                        try:
                            page.fill(dom_selector, "") 
                        except: 
                            pass # Sometimes fill fails on non-inputs
                        page.type(dom_selector, text_to_type)
                else:
                    if decision.get("action") != "done":
                        print(f"Error: Gemini chose target_id {target_id}, but it is not on the screen.")
                        
            except Exception as e:
                print(f"CRITICAL ERROR in step {step + 1}: {e}")
                # We do NOT break here, we let the loop continue to the next step or retry
                # But if it's a browser closing error, we might be doomed.
                if "TargetClosed" in str(e):
                    print("Browser closed unexpectedly. Stopping agent.")
                    break
                import traceback
                traceback.print_exc()
            
        print("\nPossible Interaction Complete.")
        input("Press Enter to close the browser...")
        browser.close()

def listen_for_goal():
    recognizer = sr.Recognizer()
    
    with sr.Microphone() as source:
        print("\nCalibrating microphone for background noise... please wait.")
        recognizer.adjust_for_ambient_noise(source, duration=2) # Crucial for accurate transcription
        
        print("\n🎙️ Agent is listening! Tell it what to do (or say 'exit' to quit).")
        print("Example: 'Go to Wikipedia and search for quantum computing.'")
        
        try:
            # Capture the audio from the mic
            audio = recognizer.listen(source, timeout=10, phrase_time_limit=15)
            print("Processing voice command...")
            
            # Translate audio to text using Google's free tier
            transcription = recognizer.recognize_google(audio)
            print(f"\n=> You said: '{transcription}'")
            return transcription.lower()
            
        except sr.WaitTimeoutError:
            print("No speech detected.")
            return None
        except sr.UnknownValueError:
            print("Could not understand the audio.")
            return None
        except sr.RequestError as e:
            print(f"API Error: {e}")
            return None

if __name__ == "__main__":
    while True:
        # 1. Wait for a voice command
        command = listen_for_goal()
        
        if command:
            if "exit" in command or "stop" in command:
                print("Shutting down agent.")
                break
                
            # 2. Extract the target website (Simple logic for the prototype)
            start_url = "https://www.google.com" # Default fallback
            if "wikipedia" in command:
                start_url = "https://www.wikipedia.org"
            elif "amazon" in command:
                start_url = "https://www.amazon.com"
                
            # 3. Launch the visual ReAct loop with your spoken goal
            run_universal_agent(start_url, command)
            
            print("\n--- Task Complete. Ready for next command. ---")