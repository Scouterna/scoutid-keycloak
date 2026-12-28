FROM node:22-alpine
WORKDIR /app
COPY server.js fixtures.js ./
COPY responses ./responses
USER node
EXPOSE 8080
CMD ["node", "server.js"]
