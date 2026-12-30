FROM node:22-alpine
WORKDIR /app
COPY server.js fixtures.js ./
USER node
EXPOSE 8080
CMD ["node", "server.js"]
