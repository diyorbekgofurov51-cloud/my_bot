# 1. Yangi fayl yaratish
echo "# Traffic Monitoring System" > README.md

# 2. requirements.txt yaratish
echo "flask==3.1.2" > requirements.txt
echo "opencv-python==4.12.0.88" >> requirements.txt
echo "ultralytics==8.3.225" >> requirements.txt
echo "numpy==2.2.6" >> requirements.txt
echo "openpyxl==3.1.5" >> requirements.txt

# 3. GitHubga joylash
git add .
git commit -m "Add Flask web server for traffic monitoring"
git push origin main
