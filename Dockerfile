FROM apify/actor-python:3.13

COPY . ./
RUN pip install --no-cache-dir .

CMD ["python", "-m", "gluecrawl_actor.main"]
