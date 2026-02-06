import os
from pymongo.mongo_client import MongoClient
from pymongo.server_api import ServerApi

mongodb_user=os.getenv("MONGODB_USER")
mongodb_password=os.getenv("MONGODB_PASSWORD")

uri = f"mongodb+srv://{mongodb_user}:{mongodb_password}@sybilbot-cluster.ai4or7j.mongodb.net/?appName=SybilBot-Cluster"

# Create a new client and connect to the server
client = MongoClient(uri, server_api=ServerApi('1'))

db = client["sybilbot"]

# Send a ping to confirm a successful connection
def ping_mongodb():
    try:
        client.admin.command('ping')
        print("Pinged your deployment. You successfully connected to MongoDB!")
    except Exception as e:
        print(e)