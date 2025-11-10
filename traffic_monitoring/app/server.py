from flask import Flask
app = Flask(__name__)

@app.route('/')
def hello():
    return 'Traffic Monitoring System ishga tushdi!'

@app.route('/traffic')
def traffic():
    return 'Traffic statistikasi'

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=7777, debug=True)
