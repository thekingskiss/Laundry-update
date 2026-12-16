# Laundry Update System

Staff add orders and change statuses on a web page. The customer gets a
WhatsApp message automatically, with SMS as a fallback.

## 1. Install (one time)
1. Install Python from python.org (tick "Add Python to PATH").
2. Open a terminal inside this folder and run:
   pip install -r requirements.txt

## 2. Set up Twilio (one time)
1. Create an account at twilio.com.
2. In the Twilio Console, copy your Account SID and Auth Token.
3. WhatsApp testing: go to Messaging > Try it out > Send a WhatsApp message.
   Follow the steps to join the sandbox (send the join code from your phone).
4. SMS: buy or use a Twilio phone number that can send SMS.

## 3. Configure
1. Copy `.env.example` to a new file named `.env`.
2. Fill in your Twilio details and choose a staff password.

## 4. Run
   python app.py
Open http://localhost:5000 in your browser and log in.

## Deploy on GitHub with Render
- Push this repository to GitHub. In Render, choose **New > Blueprint** and select the repository; Render reads `render.yaml` to configure the app and a persistent disk for its SQLite database.
- Set `STAFF_PASSWORD` to a strong password in Render's environment settings. Set Twilio variables there if you want WhatsApp/SMS updates; they are optional.
- Deploy and open the Render URL. The staff login uses `STAFF_USER` and `STAFF_PASSWORD`.
- The persistent disk is required to retain orders across deploys. Render disks require a paid service plan.

## Going live
- Sandbox only messages people who joined it. For real customers, register your
  business WhatsApp number in Twilio and get message templates approved.
- Ask customers for permission to message them (a line on the receipt is enough).
- Every message ends with: "Payment is strictly received at drop-off and pickup only." Edit PAYMENT_NOTE in app.py to change it.
- Host the app online (e.g. Render or Railway) so staff can use it from any device.
