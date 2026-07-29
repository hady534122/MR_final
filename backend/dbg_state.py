import asyncio, os
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
c = AsyncIOMotorClient(os.environ["MONGO_URL"]); db = c[os.environ["DB_NAME"]]
async def main():
    sellers = await db.sellers.find({}, {"_id":0}).to_list(50)
    print("SELLERS:")
    for s in sellers: print("  ", s)
    total = await db.cars.count_documents({})
    print("total cars", total)
    # group cars by seller_id
    pipe=[{"$group":{"_id":"$seller_id","n":{"$sum":1}}}]
    async for g in db.cars.aggregate(pipe):
        print("  seller_id", g["_id"], "cars", g["n"])
asyncio.run(main())
