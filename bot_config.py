from os import getenv
#from dotenv import load_dotenv

#load_dotenv()

TOKEN = getenv("TOKEN") # тг токен бота
admin_id = getenv("ADMIN_ID") # тг id аккаунта админа, ему бот позволяет вносить изменения и смотреть логи
max_token = getenv("MAX_TOKEN") # токен аккаунта в максе, который используется для авторизации в базе с расписанием